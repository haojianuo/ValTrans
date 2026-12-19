#!/usr/bin/env python3
"""Start the local auto-language bridge, then open VoxGo and keep both alive."""
from __future__ import annotations

import ctypes
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import urllib.error
from urllib.request import ProxyHandler, Request, build_opener

from auto_translate_proxy import (
    DEFAULT_HOST,
    DEFAULT_PORT,
    SERVICE_NAME,
    make_server,
    setup_logging,
)

ROOT = Path(__file__).resolve().parents[1]
APP_DIR = ROOT / "app"
VOXGO_APP = APP_DIR / "_internal" / "VoxGoApp.exe"
SOURCE_MAIN = APP_DIR / "main.py"
VENV_PYTHONW = ROOT / "runtime" / "venv312" / "Scripts" / "pythonw.exe"
QT_PLUGINS = ROOT / "runtime" / "venv312" / "Lib" / "site-packages" / "PyQt5" / "Qt5" / "plugins"
PASSTHROUGH_SCRIPT = ROOT / "bridge" / "voice_passthrough.py"
LOG_DIR = ROOT / "logs"
LOG_FILE = LOG_DIR / "valtrans.log"
_opener = build_opener(ProxyHandler({}))
logger = logging.getLogger("valtrans.launcher")


def bridge_running() -> bool:
    try:
        with _opener.open(Request(f"http://{DEFAULT_HOST}:{DEFAULT_PORT}/health"), timeout=1.0) as response:
            data = json.loads(response.read().decode("utf-8"))
        return bool(data.get("ok") and data.get("service") == SERVICE_NAME)
    except (OSError, ValueError, urllib.error.URLError):
        return False


def voxgo_alive() -> bool:
    """VoxGo holds this named event for as long as its GUI is running."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenEventW.restype = ctypes.c_void_p
    kernel.OpenEventW.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p]
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel.OpenEventW(0x0002, False, r"Local\VoxGo.Desktop.Activate")
    if handle:
        kernel.CloseHandle(handle)
        return True
    return False


def launch_voxgo() -> subprocess.Popen:
    if VENV_PYTHONW.is_file() and SOURCE_MAIN.is_file() and (APP_DIR / "voxgo" / "asr" / "pipeline.py").is_file():
        env = os.environ.copy()
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["QT_QPA_PLATFORM_PLUGIN_PATH"] = str(QT_PLUGINS / "platforms")
        env["QT_PLUGIN_PATH"] = str(QT_PLUGINS)
        logger.info("starting patched VoxGo source (sensitive ASR profile)")
        return subprocess.Popen(
            [str(VENV_PYTHONW), str(SOURCE_MAIN)], cwd=str(APP_DIR), env=env,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            close_fds=True,
        )
    if not VOXGO_APP.is_file():
        raise FileNotFoundError(f"找不到 VoxGo: {VOXGO_APP}")
    logger.info("starting packaged VoxGo fallback")
    return subprocess.Popen(
        [str(VOXGO_APP)], cwd=str(APP_DIR),
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        close_fds=True,
    )


def launch_passthrough() -> subprocess.Popen | None:
    """Hear teammates through the headset while VoxGo listens to the virtual speaker."""
    if not (VENV_PYTHONW.is_file() and PASSTHROUGH_SCRIPT.is_file()):
        logger.warning("voice passthrough unavailable (missing venv or script)")
        return None
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    command = [str(VENV_PYTHONW), str(PASSTHROUGH_SCRIPT)]
    input_name = os.environ.get("VALTRANS_INPUT_NAME", "").strip()
    output_name = os.environ.get("VALTRANS_OUTPUT_NAME", "").strip()
    if input_name:
        command += ["--input-name", input_name]
    if output_name:
        command += ["--output-name", output_name]
    child = subprocess.Popen(
        command, cwd=str(ROOT), env=env,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        close_fds=True,
    )
    logger.info("voice passthrough started (pid=%s)", child.pid)
    return child


def show_error(message: str) -> None:
    try:
        ctypes.windll.user32.MessageBoxW(None, message, "ValTrans 自动翻译", 0x10)
    except Exception:
        pass


def terminate_process_tree(proc: subprocess.Popen | None) -> None:
    """venv pythonw is a redirector with a child interpreter, so /T is required."""
    if proc is None or proc.poll() is not None:
        return
    try:
        subprocess.run(
            ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=4, creationflags=0x08000000,  # CREATE_NO_WINDOW
        )
    except Exception as exc:
        logger.warning("failed to stop child pid=%s: %s", proc.pid, exc)
        try:
            proc.kill()
        except OSError:
            pass


def main() -> int:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    setup_logging(LOG_FILE)
    if bridge_running():
        logger.info("bridge already running; activating existing VoxGo")
        launch_voxgo()
        return 0
    try:
        server = make_server(DEFAULT_HOST, DEFAULT_PORT)
    except OSError as exc:
        logger.exception("cannot listen on port %s", DEFAULT_PORT)
        if bridge_running():
            launch_voxgo()
            return 0
        show_error(f"无法启动翻译桥：端口 {DEFAULT_PORT} 被占用。\n{exc}")
        return 1
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.25},
                              name="valtrans-bridge", daemon=True)
    thread.start()
    logger.info("auto bridge listening on %s:%d", DEFAULT_HOST, DEFAULT_PORT)
    child: subprocess.Popen | None = None
    passthrough: subprocess.Popen | None = None
    try:
        passthrough = launch_passthrough()
        if voxgo_alive():
            logger.info("existing VoxGo found; signalling it to show")
        child = launch_voxgo()
        logger.info("requested VoxGo start (launcher child pid=%s)", child.pid)
        # This launcher normally starts VoxGo itself, so the child stays alive
        # until the user closes the overlay/tray.
        code = child.wait()
        logger.info("VoxGo closed (exit=%s); stopping bridge", code)
        return 0
    except Exception as exc:
        logger.exception("launcher error")
        show_error(f"启动失败：{exc}")
        return 1
    finally:
        terminate_process_tree(passthrough)
        server.shutdown()
        server.server_close()
        terminate_process_tree(child)


if __name__ == "__main__":
    raise SystemExit(main())
