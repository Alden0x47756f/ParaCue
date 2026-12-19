# EmotionScope

EmotionScope 是一款 Windows 桌面应用，用来回看访谈、对话和录屏。它把台词、说话人、面部动作和声音变化放在同一条时间轴上。比如，你可以搜到一句回答，点回原片，听一听对方开口前停了多久，再看看说到一半时画面里发生了什么。

**0.2.0**（Windows 11 x64）

[使用说明](docs/使用说明.md)　[从源码运行](#从源码运行)　[本机接口](#本机接口)

## 回看一段对话

1. 把视频拖到工作台，勾选「画面」「声音」「字幕」。需要看手部动作时，再打开「肢体动作」。
2. 在「转写」里搜索原话，核对发言人。点「变化」里的时间可以回到对应画面，按 `M` 留下标记。
3. 打开「反应」，对照提问前、回答中和回答后的表现。多人访谈里，先确认画面中的人与发言人是否一致。

桌面端跟着播放进度分析。暂停时分析也会停下，快进跳过的部分会留空。要连续处理多个文件，可以用[命令行批处理](docs/使用说明.md#命令行批处理)。

也可以导入录音、图片或网页视频，或选定一个窗口再框出要观察的区域。

## 复核原话

在「测谎模式（Beta）」中选择一段对话，先看本地记录。需要进一步核对时，可以在「大模型复核」里写下问题，例如「他有没有给出具体日期？请引用原话」。有前文时还可以单独引用，手写问题与视频台词分开显示。

选择「预览发送内容」可以先检查材料，也可以点「直接发送」交给当前模型。复核结果中的分数是模型对所选材料的判断。停顿、目光变化或一次微笑都可能有多种解释，不能据此判断一个人是否说谎。

## 哪些数据会离开电脑

本地文件分析和转写可以离线运行，无需大模型或 API Key。会话记录、缓存和媒体副本保存在 `data/`，个人设置保存在 `config/settings.json`。本机 HTTP 接口默认关闭。

导入网页视频会访问对应网站。配置远程模型后，测试连接会向服务商发出请求，发送分析或复核时，所选服务会收到本次提交的材料。处理私人访谈时，可以先在预览里核对原话、问题和附带的观测记录。

## 从源码运行

仓库提供源码。桌面程序、Python 环境和 `models/` 下的第三方模型文件需要在本机准备。已有完整开发环境时，直接运行项目根目录的 `EmotionScope.exe`。

以下命令在项目根目录的 PowerShell 中执行。需要 Python 3.12、uv、Node.js 22、pnpm、Rust MSVC、Visual Studio C++ 构建工具、Windows SDK、WebView2 和 FFmpeg。请确认 `ffmpeg` 在 PATH 中。使用 NVIDIA 加速还需要兼容的显卡驱动。

### 1. 安装依赖

```powershell
uv sync --project engine --locked
pnpm --dir desktop install --frozen-lockfile
$py = ".\engine\.venv\Scripts\python.exe"
```

### 2. 准备分析引擎和模型

先阅读[模型清单](models/manifest.json)和 [Py-Feat 权重说明](models/py-feat.LICENSE)。下面的命令会下载 Py-Feat 的指定版本，提取推理所需的代码，再下载并校验模型。ONNX 用于转换 YuNet 和 SFace。

```powershell
New-Item -ItemType Directory -Force .dev | Out-Null
$wheel = & $py -c "from tools.vendor_feat import URL; print(URL)"
Invoke-WebRequest -Uri $wheel -OutFile .dev\feat.zip
& $py tools\vendor_feat.py
uv pip install --python $py --no-deps "onnx==1.17.0"
& $py tools\weights.py --fetch-missing
```

模型已备齐时，运行 `& $py tools\weights.py` 即可离线校验。已有文件校验失败时，脚本会报告文件名并保留原文件。

### 3. 构建并启动桌面端

```powershell
.\tools\build-local.ps1
.\EmotionScope.exe
```

构建脚本会把可执行文件放到项目根目录。程序会从同一目录下加载引擎和模型，单独复制这个 exe 无法运行。

## 本机接口

- [输出主题](docs/modules.md)和[事件结构](docs/event.schema.json)说明各项读数、时间范围和字段含义。
- [HTTP 接口](docs/openapi.json)及 [Python 只读示例](examples/read_turns.py)展示如何读取已授权的会话。
- [示例事件](tests/fixtures/session.jsonl)可用于查看数据格式。

## 代码目录

| 路径 | 内容 |
| --- | --- |
| `desktop/src/` | Svelte 和 TypeScript 界面、播放器、时间轴、复核面板 |
| `desktop/src-tauri/` | Rust 桌面窗口、系统采集、引擎启动和命令行入口 |
| `engine/src/emotionscope/` | Python 分析引擎、转写、事件存储和本机接口 |
| `config/`、`models/` | 默认设置、第三方模型来源、校验值和许可说明 |
| `tools/` | 构建、模型准备、校验和测试脚本 |
| `engine/tests/`、`desktop/e2e/`、`tests/` | 引擎测试、桌面交互测试和示例数据 |

## 许可证

EmotionScope 的源代码和文档采用 [MIT 许可证](LICENSE)。模型权重、训练数据和第三方组件不在这份授权范围内。

Py-Feat 的代码和预训练权重适用不同条款。项目使用的 `face_multitask_v28.safetensors` 标注为非商业研究用途。各模型的来源和许可见[模型清单](models/manifest.json)。
