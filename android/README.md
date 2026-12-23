# ParaCue Android · Beta 0.1.0

[下载 APK · 356 MiB](https://github.com/Alden0x47756f/ParaCue/releases/download/android-v0.1.0-beta/ParaCue-Android-0.1.0-beta-arm64.apk) · [SHA-256](https://github.com/Alden0x47756f/ParaCue/releases/download/android-v0.1.0-beta/ParaCue-Android-0.1.0-beta-arm64.sha256) · [English](README.en.md)

用手机看一段对话，悬浮窗会显示画面中那个人的表情、语气和字幕。想回看某句话，打开「历史」，点字幕就能跳到原片。

## 第一次使用

支持 Android 13 及以上的 ARM64 手机。麦克风可以直接用。分析画面前，先导入一次 [Py-Feat 2.8](https://huggingface.co/py-feat/face_multitask_v2/resolve/d710b6f48edfed379ba422953ee2f123e250e698/face_multitask_v28.safetensors?download=true)（159 MiB）。

1. 在首页点「导入表情模型」，选「下载模型」。已有桌面版的 `models/face_multitask_v28.safetensors` 可以直接复制到手机。
2. 下载后回到 ParaCue，点「导入表情模型 → 选择文件」，选中刚才的文件。手机会自动校验和转换。
3. 选「前置摄像头」，打开「录制麦克风」，点「开始分析」。说几句话，看到说话人编号后，点「确认声音来自此人」即可查看综合倾向。

应用在手机上离线运行。[Py-Feat 权重](../models/py-feat.LICENSE)仅限非商业研究。

## 看一段对话

- **屏幕**　打开「窗口判断」和「悬浮窗」，共享整个屏幕。分析跟随主应用，跳过小窗。分屏或锁屏时停止。部分通话应用[不允许录音](https://developer.android.com/media/platform/av-capture)，此时只显示表情。
- **选人**　默认跟随主脸。点「选人」锁定一个人，离开画面后暂停，回来时继续。
- **本地音视频**　「随播放」边看边分析。「尽快处理」直接生成时间轴。两种方式都按原片时间每秒取五帧。
- **声画权重**　中文综合倾向默认给画面一半权重，声音和字幕合占另一半。选「按语气加权」后，声画有分歧且语气为愤怒或悲伤、声音和字幕综合偏负向时，后两者合占 72%。

## 回看与导出

打开「历史」，点会话回放。「校订」可以改字幕、指定说话人。「重新分析当前片段」会另存一份会话。

录制的画面、声音和分析记录保存在手机上。「导出会话」可选只导出记录和字幕，或带上素材。删除会话会一并删除它的本地素材，保留外部原片和已导出的文件。

想看耗电和温升，在分析时点「性能」。默认使用 CPU。到「设置 → 推理后端 → 校准全部模型」测一次，应用会为每个模型选择通过校验的后端。

[从源码构建与交换会话](docs/开发说明.md) · [测试记录](docs/测试记录.md) · [第三方组件](NOTICES.txt)
