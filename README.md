# ValTrans · 瓦罗兰特队友语音中文字幕

基于开源项目 [VoxGo 0.7.1](https://github.com/zxbb1190/VoxGo_game_voice_trans) 的 Windows 实时字幕工具：只监听虚拟扬声器里的队友语音，用本地 Whisper 识别，再经本机翻译桥交给大模型翻成简体中文并显示浮窗。

当前配置面向日语队友（日语优先，也兼容清晰的英语/韩语），并做了两处调整：

- 放宽 VoxGo 的低置信度过滤，只要 Whisper 识别出非空文字就送去翻译；
- 日语优先的识别与翻译提示词，内置《无畏契约 / VALORANT》特工名、报点、技能、武器术语对照。

详细的当前用法、提示词说明、换模型方法和快捷键见 **[使用说明.md](使用说明.md)**。

## 工作方式

![ValTrans 工作方式](docs/images/workflow.png)

> 图示源文件：[`docs/images/workflow.drawio`](docs/images/workflow.drawio)，可用 [draw.io](https://www.drawio.com/) 打开编辑。

## 目录结构（仓库内只保留源码）

| 路径 | 说明 |
|---|---|
| `启动翻译.cmd` | 启动入口 |
| `bridge/valtrans_launcher.py` | 同时启动翻译桥、语音回放和打过补丁的 VoxGo 源码 |
| `bridge/auto_translate_proxy.py` | 本机自动语种翻译桥（只监听 `127.0.0.1:8766`，不落盘 Key 和原文） |
| `bridge/voice_passthrough.py` | 把虚拟扬声器的声音转发到物理耳机（默认跟随 Windows 默认播放设备，`--list-devices` 查看设备名） |
| `bridge/audio_config.example.json` | 本地设备配置模板，复制为 `bridge/audio_config.json` 后可指定输入/输出设备名（该文件不入库） |
| `app/main.py` | VoxGo 源码入口 |
| `app/voxgo/` | 打过补丁的 VoxGo 源码（相对上游修改了 `asr/pipeline.py`、`asr/whisper_engine.py`） |
| `app/config.json` | 高灵敏度的 Whisper 识别配置 |
| `app/data/`、`app/assets/` | VoxGo 自带的合成短语提示与 FLEURS 语音样本（见 `ATTRIBUTION.md`） |
| `docs/images/workflow.drawio`、`workflow.png` | 工作方式架构图（draw.io 可编辑源文件与导出的 PNG） |
| `requirements.txt` | `runtime/venv312` 的 Python 依赖清单 |

以下内容**不入库**（已写入 `.gitignore`）：`runtime/` 虚拟环境、`app/_internal/` 等上游打包运行库、`app/.models/` 模型文件、`app/voxgo.bak/` 备份、`app/user_settings.json`（含 API Key）、日志、遥测和统计数据。

## 从源码运行

> 仅支持 Windows 11 x64。仓库不含 VoxGo 的打包运行库和模型，需要自己补齐。

1. 安装 Python 3.12 x64、Git，并准备一个可用的大模型 API Key。项目不绑定某一家：DeepSeek、阿里云百炼、智谱、硅基流动等平台都可直接在 VoxGo 里切换，其它 OpenAI 兼容平台可通过 `VALTRANS_UPSTREAM_URL` 接入。
2. 从上游 [VoxGo Releases](https://github.com/zxbb1190/VoxGo_game_voice_trans/releases) 下载 **0.7.1 Windows Lite** 包，解压到 `app/`，确保存在 `app/_internal/VoxGoApp.exe`。
3. 用本仓库的 `app/voxgo/`、`app/main.py`、`app/config.json` 覆盖到 `app/` 对应位置。
4. 在仓库根目录创建依赖环境并安装依赖：
   ```powershell
   py -3.12 -m venv runtime\venv312
   runtime\venv312\Scripts\python.exe -m pip install -r requirements.txt
   ```
5. 首次启动 VoxGo 时按提示下载 Whisper `small` 模型（ModelScope 源）；离线环境需自行放到 `app/.models/modelscope/Systran/faster-whisper-small/`。
6. 在 VoxGo 设置里把翻译设为 OpenAI 兼容接口：
   - 接口地址：`http://127.0.0.1:8766/v1/chat/completions`
   - 模型：按平台填写，桥会根据模型名自动路由（`deepseek-flash` → DeepSeek，`qwen-flash` → 阿里云百炼，`glm-4.7-flash` → 智谱，`tencent/Hunyuan-MT-7B` 等带 `/` 的模型 → 硅基流动；详见 [使用说明.md](使用说明.md#api--换模型)）
   - API Key：对应平台的密钥
   - 源语言：日语（Beta）
7. 双击 `启动翻译.cmd`。

### 音频设备设置

- **虚拟扬声器**：本仓库不附带虚拟声卡驱动，请先安装任意虚拟音频设备（例如 VB-CABLE），把它的播放端点重命名为 `ValTrans 扬声器`（Windows「设置 → 系统 → 声音 → 该设备 → 重命名」），再在游戏语音设置里把语音聊天输出选成它。设备名不同时，可修改下面的 `input_name` 或设置环境变量 `VALTRANS_INPUT_NAME`。
- **耳机回放**：`voice_passthrough.py` 默认把 `ValTrans 扬声器` 的声音转发到 **Windows 当前默认播放设备**（自动跳过虚拟声卡），不需要改代码。想指定某个耳机时，复制 `bridge/audio_config.example.json` 为 `bridge/audio_config.json`（已加入 `.gitignore`，不会入库），把 `output_name` 填成耳机名称，例如 `{ "output_name": "你的耳机名" }`；也可以设置环境变量 `VALTRANS_OUTPUT_NAME`，或直接给脚本传 `--output-name`。
- **查看设备名**：运行 `runtime\venv312\Scripts\python.exe bridge\voice_passthrough.py --list-devices`，会列出当前可监听的虚拟扬声器和可用的物理输出设备。

配置优先级：命令行参数 > 环境变量（`VALTRANS_INPUT_NAME` / `VALTRANS_OUTPUT_NAME`）> `bridge/audio_config.json` > 默认值（输入 `ValTrans 扬声器`，输出跟随 Windows 默认播放设备）。

> 部分虚拟声卡驱动会在设备名后用括号显示驱动自己的名字（例如 `ValTrans 扬声器 (XXX Virtual Audio)`），这是驱动层信息，不影响本工具按 `ValTrans 扬声器` 匹配。

### 使用其它大模型平台

翻译桥内置了 DeepSeek、阿里云百炼、智谱、硅基流动的路由，但这只是默认配置，不是绑定。要用其它任意 OpenAI 兼容平台（如 Moonshot、OpenRouter、本机 Ollama 等），在启动前设置环境变量 `VALTRANS_UPSTREAM_URL` 为完整的 `/chat/completions` 地址即可，模型栏填该平台的模型名、Key 填该平台的密钥，例如：

```powershell
$env:VALTRANS_UPSTREAM_URL = "https://api.moonshot.cn/v1/chat/completions"
.\runtime\venv312\Scripts\pythonw.exe .\bridge\valtrans_launcher.py
```

设置后桥会跳过内置路由，直接把请求发到这个地址；不设置时保持按模型名自动路由。

## 开源许可与声明

- 本项目基于 [VoxGo](https://github.com/zxbb1190/VoxGo_game_voice_trans)（GPL-3.0），整体以 **GPL-3.0** 发布，见 [LICENSE](LICENSE)。分发修改版时请保留上游版权与许可声明，并提供对应源代码。
- `app/voxgo/ui/_opencc/` 内的 OpenCC 组件遵循其自带 `LICENSE.txt` / `NOTICE.txt`。
- `app/assets/speech-samples/` 来自 Google FLEURS，遵循 CC BY 4.0，署名见 `app/assets/speech-samples/ATTRIBUTION.md`。
- 本项目为独立项目，未经 Riot Games 认可或授权；VALORANT、无畏契约、瓦罗兰特及相关商标归 Riot Games 所有。
- 使用第三方云服务（如 DeepSeek、阿里云百炼、智谱、硅基流动等）产生的费用和数据处理由使用者自行承担；请遵守游戏与云服务条款，并在采集/上传队友语音前征得同意。
