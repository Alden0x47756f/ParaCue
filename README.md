<p align="center"><strong>简体中文</strong> | <a href="./README.en.md">English</a></p>

<h1 align="center">
  <img src="docs/assets/paracue.svg" alt="ParaCue" width="100%">
</h1>

<p align="center"><strong>在同一条时间轴上回看原话、语气和动作</strong></p>

<p align="center">
  <a href="https://github.com/Alden0x47756f/ParaCue/releases/tag/v0.2.1"><strong>下载 Windows x64 便携版</strong></a> |
  <a href="#工作台实览"><strong>工作台实览</strong></a> |
  <a href="#核心改进">核心改进</a> |
  <a href="#模型训练与评测"><strong>模型训练与评测</strong></a> |
  <a href="#从源码运行">从源码运行</a> |
  <a href="docs/使用说明.md">使用说明</a> |
  <a href="#本机接口">开发者接口</a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Windows_11-x64-235b9d?style=flat-square" alt="Windows 11 x64">
  <a href="desktop/package.json"><img src="https://img.shields.io/badge/version-0.2.1-126b5c?style=flat-square" alt="版本 0.2.1"></a>
  <img src="https://img.shields.io/badge/Tauri_2-Svelte_5-485768?style=flat-square" alt="Tauri 2 和 Svelte 5">
  <a href="engine/pyproject.toml"><img src="https://img.shields.io/badge/Python-3.12-346e87?style=flat-square" alt="Python 3.12"></a>
  <a href="#许可证"><img src="https://img.shields.io/badge/code-MIT-126b5c?style=flat-square" alt="源码采用 MIT 许可证"></a>
</p>

**ParaCue** 是一款在 Windows 本机运行的访谈与对话分析工具。搜到一句回答，就能跳回原片，听清开口前停了多久，看看笑容出现在提问时还是回答后。转写、说话人区分、表情和动作分析都能离线运行，无需 API Key。

## 便携版下载

Windows 11 x64，两个分卷共约 2.9 GB，内含 Python、WebView2 和 FFmpeg。将两个分卷下载到同一目录，用 7-Zip 解压 **.001** 即可。

[分卷 1 (.001)](https://github.com/Alden0x47756f/ParaCue/releases/download/v0.2.1/ParaCue-0.2.1-win-x64.7z.001) | [分卷 2 (.002)](https://github.com/Alden0x47756f/ParaCue/releases/download/v0.2.1/ParaCue-0.2.1-win-x64.7z.002) | [SHA-256 校验值](https://github.com/Alden0x47756f/ParaCue/releases/download/v0.2.1/ParaCue-0.2.1-win-x64.sha256)

首次使用请先查看[模型许可](#许可证)，双击 `Setup-Models.cmd`，按 Y 从原始来源下载并校验约 1.5 GB 的模型。已有完整模型时，可直接复制到 `models/`。完成后双击 `ParaCue.exe`，右上角 CN / EN 可切换中英文。

## 工作台实览

![AMI 设计会议的两个同步机位，右侧高亮发言人 2 的转写，下方对齐表情、嘴角动作、语音活动和能量](docs/assets/workbench.png)

**“Okay, this is our agenda.”** 在「转写」里搜索 `agenda`，点击这句就能回到会议开场。把播放头停在 **01:03.520**，切换画面中的 F1 和 F2，右侧「读数」会跟着换人，底部的声音仍来自同一条会议混音。

<table>
  <tr>
    <th width="50%">左侧 F1　有笑容 87%</th>
    <th width="50%">右侧 F2　嘴角上扬 94%</th>
  </tr>
  <tr>
    <td valign="top"><a href="docs/assets/reaction.png"><img src="docs/assets/reaction.png" width="100%" alt="F1 的读数面板，愉快分数为 81.5%"></a></td>
    <td valign="top"><a href="docs/assets/contrast.png"><img src="docs/assets/contrast.png" width="100%" alt="F2 的读数面板，愉快分数为 32.1%"></a></td>
  </tr>
</table>

两人都有嘴角上扬的迹象，模型给出的「愉快」分数却相差近 50 个百分点。读数面板显示当前位置的分数，主图时间轴开启了平滑。要看笑容持续了多久，可以把整句话选出来。

<details>
<summary>查看这 6.3 秒内的两次笑容和前后对照</summary>

选中 **00:57.920–01:04.224**，在「本地观察」中选择 F1。工作台标出了两次笑容，第一次持续 401 毫秒，第二次从 00:59.600 开始，持续约 4 秒。右侧可以对照这句话之前、期间和之后的表情分数及全音轨音高。

![本地观察页面，左下列出两次笑容的起点和持续时间，右侧对照选段前后的读数](docs/assets/review.png)

</details>

> **素材与方法**　AMI Consortium 的 [AMI Meeting Corpus](https://groups.inf.ed.ac.uk/ami/corpus/)（[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)）。取自[情景式设计会议 ES2004a](https://groups.inf.ed.ac.uk/ami/download/) 原片 00:30–03:00，裁切并排展示 Closeup4 和 Closeup1，配同步的 Mix-Headset 混音。截图时间从片段开头算起。转写、曲线和动作均由本地模型生成，未经人工修正，不能据此确定参与者的内心感受。

按 `M` 标记当前位置，滚轮缩放时间轴，拖选一段可以对照或导出。桌面分析跟随播放，暂停时会停下，快进跳过的部分会留空。连续处理多个文件可用[命令行批处理](docs/使用说明.md#命令行批处理)。

## 核心改进

| 回看时的问题 | ParaCue 的做法 |
| --- | --- |
| 刚才的表情变化只出现了一帧吗？ | [Conv16](engine/src/emotionscope/vision/temporal.py) 读取同一张脸最近最多 4 秒的变化。可以切回 Py-Feat 单帧分数，逐帧核对转折。 |
| 这个人这次回答得比平时慢吗？ | [问答分析](engine/src/emotionscope/analysis/responses.py)在提问前固定个人参照，只用同一连续段内此前最多 5 分钟的记录。重叠讲话单列，样本不足时显示正在积累参照。 |
| 镜头里笑的人正在说话吗？ | 每帧最多跟踪 4 张脸。人脸与发言人独立编号，可以[分时段校订对应关系](docs/使用说明.md#多人分别分析)。归属不清时，[声画对照](engine/src/emotionscope/analysis/alignment.py)分开显示各路证据。 |
| 托腮几秒会记成多少次动作？ | [时序融合](engine/src/emotionscope/vision/posture.py)结合手、脸和上肢的连续位置，把持续动作合为一条记录并更新结束时间。肢体分析按需开启，动作不参与整段倾向打分。 |

## 模型训练与评测

两篇研究报告记录了模型的训练过程、基线对比和失败实验。

- [《从一帧表情到一句话的情绪倾向》](docs/temporal-fusion.md) 介绍 Conv16 和 Deep32 如何识别表情变化，以及声音和转写如何影响整句判断。
- [《一段回答里，哪些时刻值得回看？》](docs/ParaCue-模型训练与实验报告.md) 研究如何找回回答对应的提问，并结合笑容起落、声画反差和个人基线，筛选值得回看的时刻。

### 用连续画面识别表情

保持 Py-Feat 权重不变，用它的输出训练了一个只有 **1,046 个参数**的时序卷积分类器。它把表情分数、20 个面部动作单元、效价和唤醒度合成 29 维输入，只用当前和过去的画面。下表比较六类表情的宏 F1，每类权重相同。

| 测试集 | Py-Feat 逐帧投票 | 线性统计模型 | Conv16 | 相对投票提升 |
| --- | ---: | ---: | ---: | ---: |
| CREMA-D 留出 14 人，1,073 段 | 56.71% | 65.03% | **65.97%** | **+9.27 个百分点** |
| RAVDESS 跨库 24 人，1,055 段 | 61.57% | **74.77%** | 74.23% | **+12.67 个百分点** |

提升按未舍入的分数计算。两套数据都是表演视频。Conv16 在两套数据上都优于投票，和只看均值、标准差的线性模型各有胜负。

### 把声音和原话加回来

在 CH-SIMS v2(s) 的同一批 **715 段中文视频**上，任务是判断整段表达偏负向、中性还是正向。从 Py-Feat 逐帧投票到默认的声画等权，宏 F1 从 **39.70% 升至 57.06%**，多判对 **154 段**。单看加入声音和自动转写这一步，相对视觉融合 V1 改对了 78 段，也改错了 26 段。

![CH-SIMS v2(s) 的五种方法对比。宏 F1 依次为 39.70%、48.30%、51.09%、57.06%、57.85%。默认等权判对 428 段，按语气加权判对 437 段。](docs/assets/fusion.svg)

与逐帧投票相比，等权融合多认出了 126 段负向表达，代价是中性召回率从 **91.15% 降至 55.75%**。可选的「按语气加权」让宏 F1 再提高 0.79 个百分点。这批视频中有 44 段单看画面偏正向，结合整段内容却偏中性或负向。两种融合策略都只判对其中 22 段。

### 动作检测与推理速度

- **手部靠近脸部**　IFADV 和 AMI 的 18 场自然对话里，时序融合与连续确认让事件 F1 从 **24.8% 提高到 47.5%**。73 次标注动作命中 52 次，146 条提示中还有 94 条未匹配，适合用来筛选回看位置。
- **多人跟踪**　把 SFace 计算图中的量化与反量化操作显式展开后，在 RTX 5080 上，单张人脸的特征提取延迟中位数从 **101.521 ms 降到 2.067 ms**。计时只覆盖这一步，未计入视频解码与人脸检测。

[查看训练方法、置信区间和失败案例 →](docs/evaluation.md)　[获取混淆矩阵和事件计数 →](docs/evaluation.json)

## 数据与隐私

本地会话、缓存和媒体副本保存在 `data/`，个人设置保存在 `config/settings.json`。本机 HTTP 接口默认关闭。可在「设置 → 存储与联网」调整[保存策略](docs/使用说明.md#实时和隐私)。

导入网页视频会访问对应网站。测试远程模型连接、发送复核或开启分段分析会向所选服务发出请求。使用私人材料前，可在「预览发送内容」里检查原话、问题和附带观测。

## 从源码运行

仓库包含桌面端、分析引擎和项目训练的小模型权重。首次运行需要在本机安装依赖、下载第三方权重并构建桌面程序。已有完整开发环境时，直接运行项目根目录的 `ParaCue.exe`。

在 Windows 11 x64 上准备 Git、Python 3.12、uv、Node.js 22、pnpm、Rust MSVC、Visual Studio C++ 构建工具、Windows SDK、WebView2 和 FFmpeg。请确认 `ffmpeg` 在 PATH 中。使用 NVIDIA 加速还需要兼容的显卡驱动。

### 1. 获取源码并安装依赖

在 PowerShell 中执行。已有本地仓库时，从项目根目录的 `uv sync` 开始。

```powershell
git clone https://github.com/Alden0x47756f/ParaCue.git
Set-Location ParaCue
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
.\ParaCue.exe
```

构建脚本会把可执行文件放到项目根目录。程序会从同一目录下加载引擎和模型，单独复制这个 exe 无法运行。

## 本机接口

[命令行批处理](docs/使用说明.md#命令行批处理)可以在授权目录内按顺序分析视频，无需开启 HTTP。用 `.\ParaCue.exe --headless` 可[隐藏主窗口启动](docs/使用说明.md#后台启动)。

- [输出主题](docs/modules.md)和[事件结构](docs/event.schema.json)说明各项读数、时间范围和字段含义。
- [HTTP 接口](docs/openapi.json)及 [Python 只读示例](examples/read_turns.py)展示如何读取已授权的会话。
- [示例事件](tests/fixtures/session.jsonl)可用于查看数据格式。

<details>
<summary>代码目录</summary>

| 路径 | 内容 |
| --- | --- |
| `desktop/src/` | Svelte 和 TypeScript 界面、播放器、时间轴、复核面板 |
| `desktop/src-tauri/` | Rust 桌面窗口、系统采集、引擎启动和命令行入口 |
| `engine/src/emotionscope/` | Python 分析引擎、转写、事件存储和本机接口 |
| `config/`、`models/` | 默认设置、第三方模型来源、校验值和许可说明 |
| `tools/` | 构建、模型准备、校验和测试脚本 |
| `engine/tests/`、`desktop/e2e/`、`tests/` | 引擎测试、桌面交互测试和示例数据 |

</details>

## 许可证

ParaCue 的源代码和文档采用 [MIT 许可证](LICENSE)。截图中的 AMI 录像画面、模型权重、训练数据和第三方组件不在这份授权范围内。

Py-Feat 的代码和预训练权重适用不同条款。项目使用的 `face_multitask_v28.safetensors` 标注为非商业研究用途。各模型的来源和许可见[模型清单](models/manifest.json)。
