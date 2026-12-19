<p align="center"><a href="./README.md">简体中文</a> | <strong>English</strong></p>

<h1 align="center">
  <img src="docs/assets/paracue.svg" alt="ParaCue" width="100%">
</h1>

<p align="center"><strong>Review speech, tone, and gestures on one timeline</strong></p>

<p align="center">
  <a href="https://github.com/Alden0x47756f/ParaCue/releases/tag/v0.2.1"><strong>Download for Windows x64</strong></a> |
  <a href="#workbench-walkthrough"><strong>Workbench walkthrough</strong></a> |
  <a href="#how-it-works">How it works</a> |
  <a href="#model-training-and-evaluation"><strong>Training and evaluation</strong></a> |
  <a href="#run-from-source">Run from source</a> |
  <a href="docs/使用说明.md">User guide (Chinese)</a> |
  <a href="#local-interfaces">Developer interfaces</a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Windows_11-x64-235b9d?style=flat-square" alt="Windows 11 x64">
  <a href="desktop/package.json"><img src="https://img.shields.io/badge/version-0.2.1-126b5c?style=flat-square" alt="Version 0.2.1"></a>
  <img src="https://img.shields.io/badge/Tauri_2-Svelte_5-485768?style=flat-square" alt="Tauri 2 and Svelte 5">
  <a href="engine/pyproject.toml"><img src="https://img.shields.io/badge/Python-3.12-346e87?style=flat-square" alt="Python 3.12"></a>
  <a href="#license"><img src="https://img.shields.io/badge/code-MIT-126b5c?style=flat-square" alt="MIT-licensed source code"></a>
</p>

**ParaCue** is a Windows app for analyzing interviews and conversations on your own computer. Search for an answer and jump back to the recording to hear how long the speaker paused or see whether they smiled during the question or after answering. Transcription, speaker diarization, facial expression analysis, and gesture detection all work offline without an API key.

## Portable download

The Windows 11 x64 package includes Python, WebView2, and FFmpeg. Download both parts (about 2.9 GB in total) to the same folder, then open **.001** in 7-Zip and extract it.

[Part 1 (.001)](https://github.com/Alden0x47756f/ParaCue/releases/download/v0.2.1/ParaCue-0.2.1-win-x64.7z.001) | [Part 2 (.002)](https://github.com/Alden0x47756f/ParaCue/releases/download/v0.2.1/ParaCue-0.2.1-win-x64.7z.002) | [SHA-256 checksums](https://github.com/Alden0x47756f/ParaCue/releases/download/v0.2.1/ParaCue-0.2.1-win-x64.sha256)

Before the first run, review the [model licenses](#license). Double-click `Setup-Models.cmd` and press Y to download and verify about 1.5 GB of models from their original sources. If you already have the full set, copy the files into `models/`. Double-click `ParaCue.exe` to start. Use **CN / EN** in the upper-right corner to switch languages.

## Workbench walkthrough

![Two synchronized camera views of an AMI design meeting. The transcript highlights Speaker 2 on the right. The timeline aligns expressions, lip corner movements, speech activity, and audio energy.](docs/assets/workbench.png)

**“Okay, this is our agenda.”** Search for `agenda` in **Transcript** and click that line to jump to the opening of the meeting. Pause at **01:03.520** and switch between F1 and F2 in the video. The **Readings** panel follows the selected face. The audio track below remains the same meeting mix.

<table>
  <tr>
    <th width="50%">F1 (left) — Smile detected 87%</th>
    <th width="50%">F2 (right) — Lip corners up 94%</th>
  </tr>
  <tr>
    <td valign="top"><a href="docs/assets/reaction.png"><img src="docs/assets/reaction.png" width="100%" alt="Readings for F1 with a Happy score of 81.5%"></a></td>
    <td valign="top"><a href="docs/assets/contrast.png"><img src="docs/assets/contrast.png" width="100%" alt="Readings for F2 with a Happy score of 32.1%"></a></td>
  </tr>
</table>

Both people show raised lip corners, yet their **Happy** scores differ by nearly 50 percentage points. The panel shows scores at the playhead, while the main timeline has smoothing enabled. Select the whole sentence to see how long each smile lasted.

<details>
<summary>Compare two smiles over 6.3 seconds and see what changed before and after</summary>

Select **00:57.920–01:04.224** and choose F1 in **Local observations**. The workbench marks two smiles. The first lasts 401 ms. The second starts at 00:59.600 and lasts about four seconds. The panel on the right compares facial expression scores and pitch from the full audio mix before, during, and after the sentence.

![Local observations showing the start and duration of both smiles at lower left and a comparison of readings around the selection on the right](docs/assets/review.png)

</details>

> **Source and method** — The footage comes from the AMI Consortium’s [AMI Meeting Corpus](https://groups.inf.ed.ac.uk/ami/corpus/) ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)). We used 00:30–03:00 of [scenario-based design meeting ES2004a](https://groups.inf.ed.ac.uk/ami/download/), cropped the Closeup4 and Closeup1 views, and placed them side by side with the synchronized Mix-Headset audio. Screenshot timestamps start at the beginning of the clip. Local models generated the transcript, curves, and gesture labels without manual correction. These outputs cannot establish how the participants felt.

Press `M` to mark the current position, use the mouse wheel to zoom the timeline, or drag to select a range for comparison or export. Desktop analysis follows playback. It pauses when you pause and leaves gaps where you skip ahead. To process several files in sequence, use [command-line batch processing](docs/使用说明.md#命令行批处理).

## How it works

| Question | How ParaCue handles it |
| --- | --- |
| Did that expression last just one frame? | [Conv16](engine/src/emotionscope/vision/temporal.py) uses up to four seconds of recent history for the same face. Switch to Py-Feat’s frame-by-frame scores to inspect the change one frame at a time. |
| Did this person take longer than usual to answer? | [Response analysis](engine/src/emotionscope/analysis/responses.py) fixes a personal baseline just before the question, using up to five minutes of earlier observations from the same uninterrupted segment. It reports overlapping speech separately and indicates when it is still collecting baseline data. |
| Is the person smiling on camera also speaking? | ParaCue tracks up to four faces per frame. Faces and speakers have separate IDs. You can [correct the mapping for specific time ranges](docs/使用说明.md#多人分别分析). When the match is uncertain, [Audio and video](engine/src/emotionscope/analysis/alignment.py) displays the evidence from each source separately. |
| Does resting a chin on a hand for several seconds count as multiple gestures? | [Temporal fusion](engine/src/emotionscope/vision/posture.py) tracks the hands, face, and upper limbs over time. It records a sustained gesture once and updates its end time. Gesture analysis is optional and does not affect the overall sentiment score. |

## Model training and evaluation

Two research reports (in Chinese) cover training methods, baseline comparisons, and failed experiments.

- [From a single frame to the sentiment of an utterance](docs/temporal-fusion.md) examines how Conv16 and Deep32 track facial expressions and how audio and transcripts affect sentiment classification.
- [Which moments in an answer are worth revisiting?](docs/ParaCue-模型训练与实验报告.md) explores how to link answers to questions and use smile timing, audiovisual mismatches, and personal baselines to select moments for review.

### Recognizing expressions across frames

We kept the Py-Feat weights fixed and trained a temporal convolutional classifier with **1,046 parameters** on its outputs. Each frame contributes 29 features from expression scores, 20 facial action units, valence, and arousal. The classifier uses only the current and previous frames. The table reports macro F1, giving each of the six expression classes equal weight.

| Test set | Py-Feat frame voting | Linear model on summary statistics | Conv16 | Gain over voting |
| --- | ---: | ---: | ---: | ---: |
| CREMA-D, 14 held-out participants, 1,073 clips | 56.71% | 65.03% | **65.97%** | **+9.27 pp** |
| RAVDESS, cross-dataset test, 24 participants, 1,055 clips | 61.57% | **74.77%** | 74.23% | **+12.67 pp** |

Gains are in percentage points (pp), calculated before rounding. Both datasets contain acted performances. Conv16 beat frame voting on both datasets. Conv16 led on CREMA-D, while the linear model using only means and standard deviations led on RAVDESS.

### Adding audio and transcripts

We tested each method on the same **715 Chinese-language clips** from CH-SIMS v2(s). The task was to classify each clip’s overall sentiment as negative, neutral, or positive. Moving from Py-Feat frame voting to the default equal weighting of audio and video raised macro F1 from **39.70% to 57.06%**, with **154 more clips** classified correctly. Compared with visual fusion V1, adding audio and automatic transcripts corrected 78 predictions and introduced 26 errors.

| Method | Macro F1 | Negative recall | Neutral recall | Correct clips |
| --- | ---: | ---: | ---: | ---: |
| Py-Feat voting | 39.70% | 22.38% | 91.15% | 274 |
| Conv16 voting | 48.30% | 51.16% | 80.53% | 352 |
| Visual fusion V1 | 51.09% | 42.44% | 60.18% | 376 |
| **Equal audio and video weights** | **57.06%** | **59.01%** | **55.75%** | **428** |
| By tone | 57.85% | 64.53% | 53.98% | 437 |

Equal weighting identified 126 more negative clips than frame voting, but neutral recall fell from **91.15% to 55.75%**. The optional **By tone** setting added another 0.79 percentage points to macro F1. In 44 clips, the visuals alone suggested positive sentiment while the full clip was neutral or negative. Each fusion strategy classified only 22 of those clips correctly.

### Gesture detection and inference speed

- **Hand near face** — Across 18 natural conversations from IFADV and AMI, temporal fusion and confirmation across consecutive frames raised event F1 from **24.8% to 47.5%**. The detector matched 52 of 73 annotated gestures. Of 146 alerts, 94 had no matching annotation. Use these alerts to find moments worth reviewing.
- **Multi-person tracking** — Making quantization and dequantization explicit in the SFace computation graph reduced median feature extraction latency for one face from **101.521 ms to 2.067 ms** on an RTX 5080. The timing covers feature extraction alone and excludes video decoding and face detection.

[Training methods, confidence intervals, and failure cases →](docs/evaluation.md) | [Confusion matrices and event counts →](docs/evaluation.json)

## Data and privacy

ParaCue stores local sessions, cached files, and media copies in `data/` and personal settings in `config/settings.json`. The local HTTP interface is off by default. Adjust the [retention policy](docs/使用说明.md#实时和隐私) under **Settings → Storage and network**.

Importing a web video contacts the source website. Testing a remote model connection, submitting a review, or enabling segment analysis sends requests to the selected service. For private material, use **Preview request** to check the transcript, question, and attached observations before sending.

## Run from source

The repository includes the desktop app, analysis engine, and weights for the small models trained for this project. For a first build, install the dependencies, download the third-party weights, and build the desktop app. If you already have a complete development setup, run `ParaCue.exe` from the project root.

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

The build script places the executable in the project root. Keep it there with the engine and models. The executable cannot run on its own.

## Local interfaces

[Command-line batch processing](docs/使用说明.md#命令行批处理) analyzes videos in sequence within authorized directories without enabling HTTP. Run `.\ParaCue.exe --headless` to [start with the main window hidden](docs/使用说明.md#后台启动).

- [Output topics](docs/modules.md) and the [event schema](docs/event.schema.json) describe the readings, time ranges, and fields.
- The [HTTP API](docs/openapi.json) and [read-only Python example](examples/read_turns.py) show how to read authorized sessions.
- [Sample events](tests/fixtures/session.jsonl) illustrate the data format.

<details>
<summary>Repository layout</summary>

| Path | Contents |
| --- | --- |
| `desktop/src/` | Svelte and TypeScript UI, player, timeline, and review panel |
| `desktop/src-tauri/` | Rust desktop window, system capture, engine startup, and CLI entry point |
| `engine/src/emotionscope/` | Python analysis engine, transcription, event storage, and local interfaces |
| `config/`, `models/` | Default settings, third-party model sources, checksums, and licenses |
| `tools/` | Build, model preparation, verification, and test scripts |
| `engine/tests/`, `desktop/e2e/`, `tests/` | Engine tests, desktop interaction tests, and sample data |

</details>

## License

ParaCue’s source code and documentation are available under the [MIT License](LICENSE). This license excludes the AMI footage shown in screenshots, model weights, training data, and third-party components.

Py-Feat’s code and pretrained weights have separate terms. The `face_multitask_v28.safetensors` weights used here are designated for non-commercial research. See the [model manifest](models/manifest.json) for each model’s source and license.
