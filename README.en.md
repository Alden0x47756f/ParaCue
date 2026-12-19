<h1 align="center">ParaCue</h1>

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
  <a href="#portable-download"><strong>Download</strong></a> ·
  <a href="#features">Features</a> ·
  <a href="docs/使用说明.md">Guide (Chinese)</a> ·
  <a href="#model-training-and-evaluation">Research</a> ·
  <a href="#build-from-source">Build from source</a> ·
  <a href="https://github.com/Alden0x47756f/ParaCue/issues">Report an issue</a>
</p>

![ParaCue at 00:51.185 with the face mesh, movement log, and speech timeline](docs/assets/workbench.png)

## Features

<table>
  <tr>
    <td width="50%" valign="top"><strong>Transcript search</strong><br>Filter by speaker, search for a phrase, and jump to the recording. Correct the wording or speaker as you listen.</td>
    <td width="50%" valign="top"><strong>Question and answer replay</strong><br>Replay the exchange and click a smile to see whether it began during the question or the answer.</td>
  </tr>
  <tr>
    <td width="50%" valign="top"><strong>Multiple participants</strong><br>Click a face to follow that person’s expression curves and gestures independently.</td>
    <td width="50%" valign="top"><strong>Voice and expression</strong><br>Compare pitch, audio energy, and lip movements on one timeline. Listen for pauses around a line.</td>
  </tr>
  <tr>
    <td width="50%" valign="top"><strong>Gestures</strong><br>Filter by person and gesture, then replay moments such as folded arms or a hand resting near the chin.</td>
    <td width="50%" valign="top"><strong>Audio and video comparison</strong><br>Select 0.5–30 seconds to see where the face, voice, and transcript suggest different sentiments.</td>
  </tr>
  <tr>
    <td width="50%" valign="top"><strong>Live capture</strong><br>Analyze screen, camera, or audio recordings as you capture them. Press M to mark a moment for later.</td>
    <td width="50%" valign="top"><strong>Export and batch processing</strong><br>Export results for a selected interval or process multiple recordings from the command line.</td>
  </tr>
  <tr>
    <td colspan="2" valign="top"><strong>Optional model review</strong><br>Select a statement, add context and observations, and write a question. Preview the material before sending it to your chosen model.</td>
  </tr>
</table>

[Walkthrough](#workbench-walkthrough) · [Data and privacy](#data-and-privacy) · [Local interfaces](#local-interfaces)

## Portable download

The Windows 11 x64 package includes Python, WebView2, and FFmpeg. Download both parts (about 2.9 GB in total) to the same folder, then open **.001** in 7-Zip and extract it.

[Part 1 (.001)](https://github.com/Alden0x47756f/ParaCue/releases/download/v0.2.1/ParaCue-0.2.1-win-x64.7z.001) | [Part 2 (.002)](https://github.com/Alden0x47756f/ParaCue/releases/download/v0.2.1/ParaCue-0.2.1-win-x64.7z.002) | [SHA-256 checksums](https://github.com/Alden0x47756f/ParaCue/releases/download/v0.2.1/ParaCue-0.2.1-win-x64.sha256)

Read the [model licenses](#license), then double-click `Setup-Models.cmd` and press `Y` to download and verify about 1.5 GB of models. If you already have the full set, copy it into `models/`. Double-click `ParaCue.exe` to start. Switch languages with **CN / EN** in the upper-right corner.

## Workbench walkthrough

All three views are paused at **00:51.185** with the **478-point face mesh** enabled. Click a panel to see the full workbench with the video and timeline.

<table>
  <tr>
    <th width="33%">Responses · Review changes</th>
    <th width="33%">Transcript · Find the line</th>
    <th width="33%">Readings · Compare face and voice</th>
  </tr>
  <tr>
    <td valign="top"><a href="docs/assets/responses.png"><img src="docs/assets/responses-panel.png" width="100%" alt="Responses showing changes in volume and head movement"></a></td>
    <td valign="top"><a href="docs/assets/transcript.png"><img src="docs/assets/transcript-panel.png" width="100%" alt="Transcript highlighting the answer starting at 00:46"></a></td>
    <td valign="top"><a href="docs/assets/readings.png"><img src="docs/assets/readings-panel.png" width="100%" alt="Readings showing lip movement, pitch, and energy"></a></td>
  </tr>
</table>

<details>
<summary>Show all three full workbench screenshots</summary>

**Responses · Review changes**

![Responses · Review changes · 00:51.185](docs/assets/responses.png)

**Transcript · Find the line**

![Transcript · Find the line · 00:51.185](docs/assets/transcript.png)

**Readings · Compare face and voice**

![Readings · Compare face and voice · 00:51.185](docs/assets/readings.png)

</details>

Interview footage from 60 Minutes, [Extended Interview: Anthropic CEO Dario Amodei](https://www.youtube.com/watch?v=drOg1MMECHI). The screenshots use **33:22–34:28** of a local copy with bilingual subtitles. **00:51.185** in the clip corresponds to **34:13.185** in that copy. The subtitles are part of the video. ParaCue generated the transcript, movement labels, and timeline locally.

## Model training and evaluation

### When to try “By tone”

In [**Audio and video**](docs/使用说明.md#声画对照), the picture gets half the weight by default. Audio and the transcript share the other half. We compared this setup with frame-by-frame Py-Feat voting on **715 Chinese-language clips** from CH-SIMS v2(s). The default method classified 154 more clips correctly overall. It got 126 more negative clips and 68 more positive clips right, but missed 40 more neutral clips.

| Method | Macro F1 | Negative recall | Neutral recall | Correct clips |
| --- | ---: | ---: | ---: | ---: |
| Py-Feat voting | 39.70% | 22.38% | 91.15% | 274 |
| Conv16 voting | 48.30% | 51.16% | 80.53% | 352 |
| Visual fusion V1 | 51.09% | 42.44% | 60.18% | 376 |
| **Equal (default)** | **57.06%** | **59.01%** | **55.75%** | **428** |
| By tone | 57.85% | 64.53% | 53.98% | 437 |

Try **By tone** if missing negative statements matters more to you. Compared with **Equal**, it classified 19 more negative clips correctly, at the cost of 8 positive and 2 neutral clips.

In 44 clips, annotators rated the visuals alone as positive but the full clip as neutral or negative. Switching settings made little difference for these cases. Each method got 22 of the 44 right.

### Model training reports (in Chinese)

- [Facial Expression Recognition and Multimodal Sentiment Analysis](docs/temporal-fusion.md)<br>
  Compared with frame-by-frame Py-Feat voting, Conv16 raised macro F1 for expression recognition on CREMA-D from **56.71% to 65.97%**. Giving equal weight to facial expressions and the combined audio and transcript raised macro F1 for sentiment classification on CH-SIMS v2(s) from **39.70% to 57.06%**.
- [Question–Answer Matching and Reaction Localization in Conversations](docs/ParaCue-模型训练与实验报告.md)<br>
  On manual transcripts of 20 AMI meetings, the model improved question–answer matching F1 from **16.92% to 26.00%** and reduced false matches per hour from **22.42 to 7.56** compared with the original rules.

[Evaluation summary](docs/evaluation.md) | [Confusion matrices and event counts](docs/evaluation.json) | [Recalculate the main scores](docs/evaluation.md#复算首页数字)

## Data and privacy

<details>
<summary>Sessions stay on your computer. See storage locations, retention settings, and network requests.</summary>

ParaCue stores local sessions, cached files, and media copies in `data/` and personal settings in `config/settings.json`. The local HTTP interface is off by default. Adjust the [retention policy](docs/使用说明.md#实时和隐私) under **Settings → Storage and network**.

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

The build places `ParaCue.exe` and `paracue-cli.exe` in the project root. Keep both executables there with the engine and models.

</details>

## Local interfaces

[Command-line batch processing](docs/使用说明.md#命令行批处理) analyzes videos in sequence within authorized directories without enabling HTTP. Run `.\ParaCue.exe --headless` to [start with the main window hidden](docs/使用说明.md#后台启动).

- [Output topics](docs/modules.md) and the [event schema](docs/event.schema.json) describe the readings, time ranges, and fields.
- The [HTTP API](docs/openapi.json) and [read-only Python example](examples/read_turns.py) show how to read authorized sessions.
- [Sample events](tests/fixtures/session.jsonl) illustrate the data format.

## License

The [MIT License](LICENSE) covers ParaCue’s source code and documentation. The interview footage and subtitles, model weights, training data, and third-party components have separate terms.

The [Py-Feat weight terms](models/py-feat.LICENSE) designate `face_multitask_v28.safetensors` for noncommercial research. See the [model manifest](models/manifest.json) for sources, licenses, and checksums.
