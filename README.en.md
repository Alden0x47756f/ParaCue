<h1 align="center">
  <a id="paracue"><img src="docs/assets/paracue-wordmark.svg" alt="ParaCue" width="600"></a>
</h1>

<p align="center">
  <strong>Analyze facial expressions, tone of voice, and gestures as people speak.</strong><br>
  Emotion analysis for images, video, and audio on Windows, with offline transcription and speaker diarization.
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Windows-11%20x64-0078D4?style=flat-square" alt="Windows 11 x64">
  <a href="https://github.com/Alden0x47756f/ParaCue/releases/tag/v0.2.1"><img src="https://img.shields.io/badge/ParaCue-0.2.1-16835d?style=flat-square" alt="ParaCue 0.2.1"></a>
  &nbsp; <a href="./README.md">简体中文</a> | <strong>English</strong> &nbsp;
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-4c9ded?style=flat-square" alt="MIT"></a>
</p>

<p align="center">
  <a href="#portable-download"><strong>Download portable version</strong></a> ·
  <a href="#features">Features</a> ·
  <a href="docs/使用说明.md">Guide (Chinese)</a> ·
  <a href="#model-training-reports">Research</a> ·
  <a href="#build-from-source">Build from source</a> ·
  <a href="https://github.com/Alden0x47756f/ParaCue/issues">Report an issue</a>
</p>

https://github.com/user-attachments/assets/17c8703e-bdd3-4dbb-adb1-a11f2e8bf11a

50-second trailer · [Download in 4K](https://github.com/Alden0x47756f/ParaCue/releases/download/v0.2.1/ParaCue_EN_16x9_4K60.mp4) · Videos by [Coverr](https://coverr.co/license)

## Portable download

The Windows 11 x64 package includes Python, WebView2, and FFmpeg. Download both parts (about 2.9 GB in total) to the same folder, then extract **.001** with an archive utility.

[Part 1 (.001)](https://github.com/Alden0x47756f/ParaCue/releases/download/v0.2.1/ParaCue-0.2.1-win-x64.7z.001) | [Part 2 (.002)](https://github.com/Alden0x47756f/ParaCue/releases/download/v0.2.1/ParaCue-0.2.1-win-x64.7z.002) | [SHA-256 checksums](https://github.com/Alden0x47756f/ParaCue/releases/download/v0.2.1/ParaCue-0.2.1-win-x64.sha256)

Read the [model licenses](#license), then double-click `Setup-Models.cmd` and press `Y` to download and verify about 1.5 GB of models. If you already have the full set, copy it into `models/`. Double-click `ParaCue.exe` to start. Switch languages with **CN / EN** in the upper-right corner.

AI agents can use the built-in CLI to analyze files in batches. Structured JSON output and a local HTTP API let you integrate ParaCue into existing workflows or build your own tools.

## Features

<table>
  <tr>
    <td width="50%" valign="top"><strong>Transcription and search</strong><br>Filter by speaker or search for keywords to jump to the matching passage in the recording. Correct the transcript or speaker labels as you listen.</td>
    <td width="50%" valign="top"><strong>Live capture</strong><br>Analyze your screen, camera feed, or audio as you record. Press M or right-click the timeline to mark a moment for later.</td>
  </tr>
  <tr>
    <td width="50%" valign="top"><strong>Multi-person tracking</strong><br>Click a face to switch between people and view each person’s expression curves and movement history.</td>
    <td width="50%" valign="top"><strong>Voice and facial expressions</strong><br>Compare pitch, audio energy, and lip corner movements on one timeline. A temporal model smooths the readings and predicts how they change.</td>
  </tr>
  <tr>
    <td width="50%" valign="top"><strong>Gestures</strong><br>Filter by person and gesture to find moments when someone folds their arms or brings a hand to their chin. Click an entry to replay the gesture from start to finish.</td>
    <td width="50%" valign="top"><strong>Export and batch processing</strong><br>Drag across the timeline to export results for just that interval. You can also process multiple videos in sequence from the command line.</td>
  </tr>
  <tr>
    <td colspan="2" valign="top"><strong>Emotion analysis with an LLM</strong><br>Select a time range and enter your question. ParaCue automatically includes the surrounding dialogue and recorded observations for a local or cloud model to analyze. Supported APIs include OpenAI Chat Completions, OpenAI Responses, and Anthropic Messages.</td>
  </tr>
</table>

[Workbench screenshots](#workbench-screenshots) · [Data and privacy](#data-and-privacy) · [Local interfaces](#local-interfaces)

## Workbench screenshots

![ParaCue at 00:51.185 with the face mesh, movement log, and speech timeline](docs/assets/workbench.png)

<table>
  <tr>
    <th width="33%">Responses</th>
    <th width="33%">Transcript</th>
    <th width="33%">Readings</th>
  </tr>
  <tr>
    <td valign="top"><a href="docs/assets/responses.png"><img src="docs/assets/responses-panel.png" width="100%" alt="Responses showing changes in volume and head movement across turns"></a></td>
    <td valign="top"><a href="docs/assets/transcript.png"><img src="docs/assets/transcript-panel.png" width="100%" alt="Transcript highlighting Speaker 2’s answer starting at 00:46"></a></td>
    <td valign="top"><a href="docs/assets/readings.png"><img src="docs/assets/readings-panel.png" width="100%" alt="Readings showing raised lip corners, pitch, and energy"></a></td>
  </tr>
</table>

## Model training and applications

### When should I use “By tone”?

A speaker might smile while sounding annoyed, or keep a calm expression even as sadness comes through in their voice. Try **By tone** when the speaker’s expression and tone of voice don’t match.

In [**Audio and video**](docs/使用说明.md#声画对照), ParaCue gives equal weight to facial expressions (50%) and the voice and transcript combined (50%). With **By tone** enabled, ParaCue checks whether the voice and transcript together suggest negative sentiment while the face suggests otherwise. If it also detects an angry or sad tone for enough of the clip, the weight shifts to 72% for the voice and transcript and 28% for facial expressions. Otherwise, the default weights stay in place.

### Model training reports

- [Facial Expression Recognition and Multimodal Sentiment Analysis](docs/facial-expression-recognition-and-multimodal-sentiment-analysis.md)<br>
  Compared with frame-by-frame Py-Feat voting, Conv16 raised macro F1 for expression recognition on CREMA-D from **56.71% to 65.97%**. Giving equal weight to facial expressions and the combined audio and transcript raised macro F1 for sentiment classification on CH-SIMS v2(s) from **39.70% to 57.06%**.
- [Question–Answer Matching and Reaction Localization in Conversations](docs/question-answer-matching-and-reaction-localization-in-conversations.md)<br>
  On manual transcripts of 20 AMI meetings, the model improved question–answer matching F1 from **16.92% to 26.00%** and reduced false matches per hour from **22.42 to 7.56** compared with the original rules.

[Evaluation summary](docs/evaluation.md) | [Confusion matrices and event counts](docs/evaluation.json) | [Recalculate the main scores](docs/evaluation.md#复算首页数字)

## Data and privacy

<details>
<summary>Sessions stay on your computer. See storage locations, retention settings, and network requests.</summary>

ParaCue stores local sessions, cached files, and media copies in `data/` and personal settings in `config/settings.json`. The local HTTP interface is off by default. Before working with private recordings, you can adjust the [retention policy](docs/使用说明.md#实时和隐私) under **Settings → Storage and network**.

Importing a web video contacts the source website. Testing a remote connection, requesting a review, or enabling automatic segment analysis sends requests to the selected service. Before submitting a review, use **Preview request** to check the transcript, question, and any observations you’ve included.

</details>

## Build from source

<details>
<summary>Windows 11 x64 · Requirements, model downloads, and PowerShell build commands</summary>

The repository includes the desktop app, the analysis engine, and weights for the small models trained for ParaCue. Download third-party weights separately.

On Windows 11 x64, install Git, Python 3.12, uv, Node.js 22, pnpm, the Rust MSVC toolchain, Visual Studio C++ Build Tools, the Windows SDK, WebView2, and FFmpeg. Make sure `ffmpeg` is on your PATH. NVIDIA acceleration also requires a compatible graphics driver.

### 1. Get the source and install dependencies

Run these commands in PowerShell. If you already have a local checkout, start with `uv sync` in the project root.

```powershell
git clone https://github.com/Alden0x47756f/ParaCue.git
Set-Location ParaCue
uv sync --project engine --locked
pnpm --dir desktop install --frozen-lockfile
$py = ".\engine\.venv\Scripts\python.exe"
```

### 2. Prepare the engine and models

Read the [model manifest](models/manifest.json) and the [Py-Feat weight terms](models/py-feat.LICENSE) first. The commands below download the pinned version of Py-Feat, extract the code required for inference, then download and verify the models. ONNX is used to convert YuNet and SFace.

```powershell
New-Item -ItemType Directory -Force .dev | Out-Null
$wheel = & $py -c "from tools.vendor_feat import URL; print(URL)"
Invoke-WebRequest -Uri $wheel -OutFile .dev\feat.zip
& $py tools\vendor_feat.py
uv pip install --python $py --no-deps "onnx==1.17.0"
& $py tools\weights.py --fetch-missing
```

If you already have all the models, run `& $py tools\weights.py` to verify them offline. If an existing file fails verification, the script reports its name and leaves it in place.

### 3. Build and launch the desktop app

```powershell
.\tools\build-local.ps1
.\ParaCue.exe
```

The build places `ParaCue.exe` and `paracue-cli.exe` in the project root. Keep both executables there with the engine and models. The executables won’t run on their own.

</details>

## Local interfaces

[Command-line batch processing](docs/使用说明.md#命令行批处理) analyzes videos in sequence within authorized directories without enabling HTTP. Run `.\ParaCue.exe --headless` to [start with the main window hidden](docs/使用说明.md#后台启动).

- [Output topics](docs/modules.md) and the [event schema](docs/event.schema.json) describe the readings, time ranges, and fields.
- The [HTTP API](docs/openapi.json) and [read-only Python example](examples/read_turns.py) show how to read authorized sessions.
- [Sample events](tests/fixtures/session.jsonl) illustrate the data format.

## License

The [MIT License](LICENSE) covers ParaCue’s source code and documentation. The interview footage and subtitles, model weights, training data, and third-party components have separate terms.

The [Py-Feat weight terms](models/py-feat.LICENSE) designate `face_multitask_v28.safetensors` for noncommercial research. See the [model manifest](models/manifest.json) for sources, licenses, and checksums.
