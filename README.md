<h1 align="center">ParaCue</h1>

<p align="center">
  <strong>帮助你分析人物说话时的表情、语气和动作。</strong><br>
  Windows 图片、视频与语音情绪分析工具，支持离线转写、区分发言人。
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Windows-11%20x64-0078D4?style=flat-square" alt="Windows 11 x64">
  <a href="https://github.com/Alden0x47756f/ParaCue/releases/tag/v0.2.1"><img src="https://img.shields.io/badge/ParaCue-0.2.1-16835d?style=flat-square" alt="ParaCue 0.2.1"></a>
  &nbsp; <strong>简体中文</strong> | <a href="./README.en.md">English</a> &nbsp;
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-4c9ded?style=flat-square" alt="MIT"></a>
</p>

<p align="center">
  <a href="#便携版下载"><strong>下载便携版</strong></a> ·
  <a href="#功能">功能</a> ·
  <a href="docs/使用说明.md">使用说明</a> ·
  <a href="#模型训练与评测">研究报告</a> ·
  <a href="#从源码构建">从源码构建</a> ·
  <a href="https://github.com/Alden0x47756f/ParaCue/issues">反馈问题</a>
</p>

![ParaCue 工作台在 00:51.185 显示人脸网格、动作记录和语音时间轴](docs/assets/workbench.png)

## 功能

<table>
  <tr>
    <td width="50%" valign="top"><strong>转写与检索</strong><br>按发言人筛选，搜关键词跳回原片。观察到识别错误，也可以直接校订原话和发言人。</td>
    <td width="50%" valign="top"><strong>实时采集</strong><br>录制屏幕、摄像头或声音，边采集边分析。按 M 或右键时间轴标记想回看的时刻。</td>
  </tr>
  <tr>
    <td width="50%" valign="top"><strong>多人跟踪</strong><br>点画面中的人脸切换观察对象，可分别查看每个人的表情曲线和动作记录。</td>
    <td width="50%" valign="top"><strong>语音与表情</strong><br>在同一条时间轴上对照音高、能量和嘴角变化，通过时序模型实现分析指数平滑与预测。</td>
  </tr>
  <tr>
    <td width="50%" valign="top"><strong>肢体动作</strong><br>按人和动作筛选抱臂、手靠下巴等片段，点记录回看动作的起止过程。</td>
    <td width="50%" valign="top"><strong>导出与批处理</strong><br>拖选时间范围，只导出这段的分析结果。也可以用命令行依次处理多个视频。</td>
  </tr>
  <tr>
    <td width="50%" valign="top"><strong>实时采集</strong><br>录制屏幕、摄像头或声音，边采集边分析。按 M 标记想回看的时刻。</td>
    <td width="50%" valign="top"><strong>导出与批处理</strong><br>拖选时间范围，只导出这段的分析结果。也可以用命令行依次处理多个视频。</td>
  </tr>
  <tr>
    <td colspan="2" valign="top"><strong>大模型情绪分析</strong><br>选中一段时间轴，自动附上对话上下文与观测记录，写下想核对的问题，交由云端/本地LLM进行综合分析，支持OpenAl Chat Completions，OpenAl Responses，Anthropic Messages协议。</td>
  </tr>
</table>

[工作台实览](#工作台实览) · [数据与隐私](#数据与隐私) · [本机接口](#本机接口)

## 便携版下载

把两个分卷下载到同一目录，用 7-Zip 解压 **.001**。便携版适用于 Windows 11 x64，共约 2.9 GB，内含 Python、WebView2 和 FFmpeg。

[分卷 1 (.001)](https://github.com/Alden0x47756f/ParaCue/releases/download/v0.2.1/ParaCue-0.2.1-win-x64.7z.001) | [分卷 2 (.002)](https://github.com/Alden0x47756f/ParaCue/releases/download/v0.2.1/ParaCue-0.2.1-win-x64.7z.002) | [SHA-256 校验值](https://github.com/Alden0x47756f/ParaCue/releases/download/v0.2.1/ParaCue-0.2.1-win-x64.sha256)

先看[模型许可](#许可证)，再双击 `Setup-Models.cmd`，按 `Y` 下载并校验约 1.5 GB 的模型。已有完整模型可直接复制到 `models/`。双击 `ParaCue.exe` 启动，右上角的 **CN / EN** 可以切换语言。

## 工作台实览

三张截图都停在 **00:51.185**，已开启 **478 点人脸网格**。点击任一面板，查看带视频和时间轴的完整工作台。

<table>
  <tr>
    <th width="33%">反应 · 回看前后变化</th>
    <th width="33%">转写 · 定位原话</th>
    <th width="33%">读数 · 对照表情与声音</th>
  </tr>
  <tr>
    <td valign="top"><a href="docs/assets/responses.png"><img src="docs/assets/responses-panel.png" width="100%" alt="反应页列出前后发言中的音量和头部动作变化"></a></td>
    <td valign="top"><a href="docs/assets/transcript.png"><img src="docs/assets/transcript-panel.png" width="100%" alt="转写页高亮发言人 2 从 00:46 开始的回答"></a></td>
    <td valign="top"><a href="docs/assets/readings.png"><img src="docs/assets/readings-panel.png" width="100%" alt="读数页显示嘴角上扬、音高和能量"></a></td>
  </tr>
</table>

<details>
<summary>展开查看三张完整工作台截图</summary>

**反应 · 回看前后变化**

![反应 · 回看前后变化 · 00:51.185](docs/assets/responses.png)

**转写 · 定位原话**

![转写 · 定位原话 · 00:51.185](docs/assets/transcript.png)

**读数 · 对照表情与声音**

![读数 · 对照表情与声音 · 00:51.185](docs/assets/readings.png)

</details>

画面来自《60 Minutes》访谈 [Extended Interview: Anthropic CEO Dario Amodei](https://www.youtube.com/watch?v=drOg1MMECHI)。截图使用本地双语字幕版的 **33:22–34:28**，片段内的 **00:51.185** 对应本地视频的 **34:13.185**。画面中的双语字幕来自视频，右侧转写、动作和时间轴由 ParaCue 在本机生成。

## 模型训练与评测

### 什么时候值得试试「按语气加权」

在[「声画对照」](docs/使用说明.md#声画对照)里，画面默认占一半权重，声音和转写合占另一半。用 CH-SIMS v2(s) 的 **715 段中文视频**判断整段表达偏负向、中性还是正向，这套方案比 Py-Feat 逐帧投票多判对了 154 段。负向多了 126 段，正向多了 68 段，中性少了 40 段。

![CH-SIMS v2(s) 的五种方法对比。宏 F1 依次为 39.70%、48.30%、51.09%、57.06%、57.85%。默认等权判对 428 段，按语气加权判对 437 段。](docs/assets/fusion.svg)

如果想少漏掉负向表达，可以试试「按语气加权」。在这批视频里，它比等权多判对 19 段负向表达，同时少判对 8 段正向和 2 段中性表达。

不过，有 44 段视频，标注者单看画面觉得偏正向，听到声音和原话后却评为中性或负向。要找这类反差，换设置帮助不大。两种方法各判对了 22 段。

### 模型训练报告

- [《面部表情识别与多模态情绪倾向分析》](docs/temporal-fusion.md)<br>
  与 Py-Feat 逐帧投票相比，Conv16 在 CREMA-D 上的表情识别宏 F1 从 **56.71% 提高到 65.97%**，声画等权融合在 CH-SIMS v2(s) 上的情绪倾向分类宏 F1 从 **39.70% 提高到 57.06%**。
- [《对话中的问答匹配与反应定位》](docs/ParaCue-模型训练与实验报告.md)<br>
  在 20 场 AMI 会议的人工转写测试中，问答匹配模型的 F1 从原规则的 **16.92% 提高到 26.00%**，每小时误报从 **22.42 次降至 7.56 次**。

[评测汇总](docs/evaluation.md) | [混淆矩阵和事件计数](docs/evaluation.json) | [复算主要分数](docs/evaluation.md#复算首页数字)

## 数据与隐私

<details>
<summary>所有会话数据均保存在本机。查看保存位置、保留设置和联网条件</summary>

会话、缓存和媒体副本保存在 `data/`，个人设置保存在 `config/settings.json`。本机 HTTP 接口默认关闭。处理私人素材前，可在「设置 → 存储与联网」调整[保存策略](docs/使用说明.md#实时和隐私)。

导入网页视频会访问来源网站。测试远程模型连接、提交复核或开启分段分析会向所选服务发出请求。提交复核前，点「预览发送内容」检查原话、问题和附带的观测记录。

</details>

## 从源码构建

<details>
<summary>Windows 11 x64 · 查看环境要求、模型下载和 PowerShell 构建命令</summary>

仓库包含桌面端、分析引擎和项目训练的小模型权重。第三方权重需另行下载。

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

先阅读[模型清单](models/manifest.json)和 [Py-Feat 权重说明](models/py-feat.LICENSE)。下面的命令从指定版本的 Py-Feat 中提取推理代码，再下载并校验模型。ONNX 用于转换 YuNet 和 SFace。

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

构建后，`ParaCue.exe` 和 `paracue-cli.exe` 都在项目根目录。请保留同目录下的引擎和模型，单独复制可执行文件无法运行。

</details>

## 本机接口

[命令行批处理](docs/使用说明.md#命令行批处理)可以在授权目录内按顺序分析视频，无需开启 HTTP。用 `.\ParaCue.exe --headless` 可[隐藏主窗口启动](docs/使用说明.md#后台启动)。

- [输出主题](docs/modules.md)和[事件结构](docs/event.schema.json)说明各项读数、时间范围和字段含义。
- [HTTP 接口](docs/openapi.json)及 [Python 只读示例](examples/read_turns.py)展示如何读取已授权的会话。
- [示例事件](tests/fixtures/session.jsonl)可用于查看数据格式。

## 许可证

ParaCue 的源代码和文档采用 [MIT 许可证](LICENSE)。截图中的访谈画面及字幕、模型权重、训练数据和第三方组件各有自己的许可。

项目使用的 [Py-Feat 权重](models/py-feat.LICENSE) `face_multitask_v28.safetensors` 限非商业研究使用。其他模型的来源、许可和校验值见[模型清单](models/manifest.json)。
