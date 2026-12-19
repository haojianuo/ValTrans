#!/usr/bin/env python3
"""Play whatever goes to the ValTrans virtual speaker through the real headset.

This is intentionally independent of third-party translator apps. VoxGo listens
to the same virtual speaker's WASAPI loopback for subtitles; this small
forwarder makes the teammate voices audible through the physical headset.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import logging
import os
from pathlib import Path
import time

import pyaudiowpatch as pyaudio


DEFAULT_INPUT_NAME = "ValTrans 扬声器"
DEFAULT_OUTPUT_NAME = ""  # empty = follow Windows' current default playback device
FRAMES_PER_BUFFER = 480  # 10 ms at 48 kHz
ROOT = Path(__file__).resolve().parents[1]
LOG_FILE = ROOT / "logs" / "audio-passthrough.log"
CONFIG_FILE = Path(__file__).resolve().parent / "audio_config.json"
VIRTUAL_OUTPUT_KEYWORDS = ("valtrans", "virtual audio", "virtual cable", "vb-audio", "voicemeeter", "dubbing ai")
_mutex_handle = None


def is_virtual_endpoint(name: str) -> bool:
    folded = name.casefold()
    return any(word in folded for word in VIRTUAL_OUTPUT_KEYWORDS)


def load_audio_config(logger: logging.Logger) -> dict:
    """Read optional local device overrides from bridge/audio_config.json."""
    try:
        data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        logger.warning("无法读取 %s：%s", CONFIG_FILE, exc)
        return {}
    return data if isinstance(data, dict) else {}


def resolve_device_setting(cli_value: str | None, env_name: str, config_key: str,
                           default: str, config: dict, logger: logging.Logger) -> str:
    """Priority: command-line argument > environment variable > local config file > default."""
    if cli_value and cli_value.strip():
        return cli_value.strip()
    env_value = os.environ.get(env_name, "").strip()
    if env_value:
        return env_value
    config_value = config.get(config_key)
    if isinstance(config_value, str) and config_value.strip():
        return config_value.strip()
    return default


def setup_logging() -> None:
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-7s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=[logging.FileHandler(LOG_FILE, encoding="utf-8")],
    )


def acquire_single_instance() -> bool:
    global _mutex_handle
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    _mutex_handle = kernel.CreateMutexW(None, 0, r"Local\ValTrans.VoicePassthrough")
    return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS


def find_loopback_capture(p, wanted: str):
    for info in p.get_loopback_device_info_generator():
        if wanted.casefold() in str(info.get("name", "")).casefold() and int(info.get("maxInputChannels", 0) or 0) > 0:
            return info
    return None


def find_headset_output(p, wanted: str):
    wasapi = p.get_host_api_info_by_type(pyaudio.paWASAPI)
    host_index = int(wasapi["index"])
    candidates = []
    for index in range(p.get_device_count()):
        info = p.get_device_info_by_index(index)
        if int(info.get("hostApi", -1)) != host_index or info.get("isLoopbackDevice"):
            continue
        name = str(info.get("name", ""))
        if int(info.get("maxOutputChannels", 0) or 0) <= 0:
            continue
        # Never play back into ValTrans or other virtual endpoints.
        if is_virtual_endpoint(name):
            continue
        candidates.append(info)
        if wanted and wanted.casefold() in name.casefold():
            return info
    # No explicit device (or it is not plugged in): follow Windows' current
    # default physical WASAPI output rather than falling silent.
    default_index = int(wasapi.get("defaultOutputDevice", -1))
    for info in candidates:
        if int(info["index"]) == default_index:
            return info
    return candidates[0] if candidates else None


def list_devices() -> int:
    """Print selectable loopback inputs and physical outputs, then exit."""
    p = pyaudio.PyAudio()
    try:
        wasapi = p.get_host_api_info_by_type(pyaudio.paWASAPI)
        host_index = int(wasapi["index"])
        default_index = int(wasapi.get("defaultOutputDevice", -1))
        print("虚拟扬声器 / 可监听的 loopback 输入：")
        for info in p.get_loopback_device_info_generator():
            if int(info.get("maxInputChannels", 0) or 0) > 0:
                print("  -", info.get("name"))
        print("物理输出设备（可填到 output_name / VALTRANS_OUTPUT_NAME）：")
        for index in range(p.get_device_count()):
            info = p.get_device_info_by_index(index)
            if int(info.get("hostApi", -1)) != host_index or info.get("isLoopbackDevice"):
                continue
            name = str(info.get("name", ""))
            if int(info.get("maxOutputChannels", 0) or 0) <= 0 or is_virtual_endpoint(name):
                continue
            mark = "（当前系统默认）" if index == default_index else ""
            print("  -", name + mark)
    finally:
        p.terminate()
    return 0


def convert_channels(data: bytes, in_channels: int, out_channels: int) -> bytes:
    if in_channels == out_channels:
        return data
    if in_channels == 2 and out_channels == 1:
        samples = memoryview(data).cast("h")
        values = [(samples[i] + samples[i + 1]) // 2 for i in range(0, len(samples) - 1, 2)]
        return b"".join(int(x).to_bytes(2, "little", signed=True) for x in values)
    if in_channels == 1 and out_channels == 2:
        samples = memoryview(data).cast("h")
        out = bytearray(len(data) * 2)
        view = memoryview(out).cast("h")
        for i, value in enumerate(samples):
            view[2 * i] = value
            view[2 * i + 1] = value
        return bytes(out)
    raise ValueError(f"unsupported channel conversion {in_channels}->{out_channels}")


def pump(p, input_info, output_info, logger) -> None:
    in_index = int(input_info["index"])
    out_index = int(output_info["index"])
    in_channels = 2 if int(input_info.get("maxInputChannels", 0) or 0) >= 2 else 1
    out_channels = 2 if int(output_info.get("maxOutputChannels", 0) or 0) >= 2 else 1
    in_rate = int(float(input_info.get("defaultSampleRate", 48000) or 48000))
    out_rate = int(float(output_info.get("defaultSampleRate", 48000) or 48000))
    if in_rate != out_rate:
        raise RuntimeError(f"采样率不一致：{in_rate}Hz -> {out_rate}Hz")
    logger.info("passthrough using input=[%s] %s (%sHz/%sch) -> output=[%s] %s (%sHz/%sch)",
                in_index, input_info.get("name"), in_rate, in_channels,
                out_index, output_info.get("name"), out_rate, out_channels)
    capture = p.open(format=pyaudio.paInt16, channels=in_channels, rate=in_rate,
                     input=True, input_device_index=in_index, frames_per_buffer=FRAMES_PER_BUFFER)
    playback = p.open(format=pyaudio.paInt16, channels=out_channels, rate=out_rate,
                      output=True, output_device_index=out_index, frames_per_buffer=FRAMES_PER_BUFFER)
    try:
        while True:
            try:
                data = capture.read(FRAMES_PER_BUFFER, exception_on_overflow=False)
            except Exception as exc:
                logger.warning("capture stream ended: %s: %s", type(exc).__name__, exc)
                break
            if not data:
                continue
            try:
                playback.write(convert_channels(data, in_channels, out_channels))
            except Exception as exc:
                logger.warning("playback stream ended: %s: %s", type(exc).__name__, exc)
                break
    finally:
        for stream in (playback, capture):
            try:
                stream.stop_stream()
                stream.close()
            except Exception:
                pass


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Forward the ValTrans virtual speaker to a physical playback device")
    parser.add_argument("--input-name", default=None,
                        help=f"要监听的虚拟扬声器名称（默认：{DEFAULT_INPUT_NAME}；也可用环境变量 VALTRANS_INPUT_NAME 或 bridge/audio_config.json）")
    parser.add_argument("--output-name", default=None,
                        help="要回放到的物理输出设备名（留空则跟随 Windows 默认播放设备；也可用环境变量 VALTRANS_OUTPUT_NAME 或 bridge/audio_config.json）")
    parser.add_argument("--list-devices", action="store_true", help="列出可选的扬声器和物理输出设备名称后退出")
    args = parser.parse_args(argv)
    if args.list_devices:
        return list_devices()
    setup_logging()
    logger = logging.getLogger("valtrans.passthrough")
    config = load_audio_config(logger)
    input_name = resolve_device_setting(args.input_name, "VALTRANS_INPUT_NAME", "input_name",
                                        DEFAULT_INPUT_NAME, config, logger)
    output_name = resolve_device_setting(args.output_name, "VALTRANS_OUTPUT_NAME", "output_name",
                                         DEFAULT_OUTPUT_NAME, config, logger)
    if not acquire_single_instance():
        logger.info("another passthrough is already running; exiting")
        return 0
    logger.info("voice passthrough started (input=%r output=%r)", input_name, output_name)
    while True:
        p = None
        try:
            p = pyaudio.PyAudio()
            capture_info = find_loopback_capture(p, input_name)
            output_info = find_headset_output(p, output_name)
            if capture_info is None:
                raise RuntimeError(f"找不到虚拟扬声器：{input_name}（运行 --list-devices 查看可用设备名，或检查 audio_config.json / VALTRANS_INPUT_NAME）")
            if output_info is None:
                raise RuntimeError("找不到可用的物理输出设备（运行 --list-devices 查看设备名）")
            actual_output = str(output_info.get("name", ""))
            if output_name and output_name.casefold() not in actual_output.casefold():
                logger.warning("未找到名为 %r 的输出设备，改用系统默认输出：[%s] %s",
                               output_name, output_info.get("index"), actual_output)
            elif not output_name:
                logger.info("未指定输出设备，使用系统默认播放设备：[%s] %s",
                            output_info.get("index"), actual_output)
            pump(p, capture_info, output_info, logger)
        except Exception as exc:
            logger.warning("passthrough retry: %s: %s", type(exc).__name__, exc)
        finally:
            if p is not None:
                try:
                    p.terminate()
                except Exception:
                    pass
        time.sleep(1.0)


if __name__ == "__main__":
    raise SystemExit(main())
