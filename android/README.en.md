# ParaCue Android · Beta 0.1.0

[Download APK · 356 MiB](https://github.com/Alden0x47756f/ParaCue/releases/download/android-v0.1.0-beta/ParaCue-Android-0.1.0-beta-arm64.apk) · [SHA-256](https://github.com/Alden0x47756f/ParaCue/releases/download/android-v0.1.0-beta/ParaCue-Android-0.1.0-beta-arm64.sha256) · [简体中文](README.md)

Follow one person’s expressions, tone and captions in a floating window. In History, tap a caption to replay that moment. The app interface is in Chinese.

## Setup

Requires Android 13 or later on ARM64. Microphone analysis works immediately. To analyze faces, import [Py-Feat 2.8](https://huggingface.co/py-feat/face_multitask_v2/resolve/d710b6f48edfed379ba422953ee2f123e250e698/face_multitask_v28.safetensors?download=true) once (159 MiB).

1. Tap **导入表情模型 → 下载模型** to download the file. You can also copy `models/face_multitask_v28.safetensors` from the Windows version.
2. Return to ParaCue, tap **导入表情模型 → 选择文件** and choose the file. The phone verifies and converts it locally.
3. Select **前置摄像头** (front camera), enable **录制麦克风** and tap **开始分析**. After a speaker ID appears, tap **确认声音来自此人** if the voice belongs to the selected person.

Analysis runs offline. [Py-Feat weights](../models/py-feat.LICENSE) are for noncommercial research.

## Using the app

- **Screen (屏幕)**. Enable window detection and the overlay, then share the entire screen. Analysis follows the main app, skips floating windows and stops on split screen or lock. [Playback capture](https://developer.android.com/media/platform/av-capture) can be unavailable during calls. Facial analysis continues.
- **Select a person (选人)**. Lock onto a face. Analysis pauses when the person leaves and resumes when they return.
- **Local media (本地音视频)**. Follow playback or process the file as fast as possible. Both modes sample five frames per second of source time.
- **Fusion (声画权重)**. For Chinese speech, video and audio with text each get half the weight. Optional tone weighting raises the audio and text share to 72% when they indicate negative sentiment, the tone is angry or sad and video disagrees.

## Review and export

Open **历史** to replay a session. Use **校订** to edit captions or associate a speaker with a face. Reanalyzing a clip creates a separate session.

Recordings and results stay on the phone. Use **导出会话** to export records and captions with or without media. Deleting a session removes its local media and records. Original files and previous exports are kept.

Tap **性能** during analysis to check power and temperature. The app starts on CPU. To test compatible accelerators, choose **设置 → 推理后端 → 校准全部模型**.

[Build and exchange sessions (Chinese)](docs/开发说明.md) · [Tests (Chinese)](docs/测试记录.md) · [Third-party notices](NOTICES.txt)
