# EmotionScope 输出主题

时间使用源媒体毫秒。区间为左闭右开。点事件的起止相同。按同一会话内的事件 ID 保留最新修订。

| 主题 | 读数 | 必需输入 | 字段 | 点值有效期 |
|---|---|---|---|---|
| `face.box` | 人脸框 | visual | xywh、det_score | 220 ms |
| `face.mesh` | 人脸网格 | visual | points、layout | 220 ms |
| `face.shape` | 形状权重 | visual | weights | 220 ms |
| `face.au` | 动作单元 | visual | values、scale | 500 ms |
| `face.pose` | 人脸姿态 | visual | yaw_deg、pitch_deg、roll_deg | 220 ms |
| `face.expression` | 面部表情 | visual | scores、top、valence、arousal、temporal、dynamics | 500 ms |
| `face.action` | 面部动作 | visual | kind、peak_ms、strength、evidence | 0 ms |
| `body.action` | 肢体动作 | visual | kind、samples | 0 ms |
| `body.motion` | 手臂运动速度 | visual | from_ms、arm_speed、joints | 350 ms |
| `audio.vad` | 语音活动 | audio | speech、p_speech | 220 ms |
| `audio.prosody` | 韵律特征 | audio | f0_hz、rms_dbfs、pause_ms、spectral_ratio_db | 220 ms |
| `audio.expression` | 语音表情 | audio | label、score、events、speaker_id、solo_ms | 0 ms |
| `speech.text` | 语音文本 | audio | text、language、final、speaker_id | 0 ms |
| `state.expression` | 综合表情 | any | top、scores、basis、attribution、conflict | 500 ms |
| `system.quality` | 系统质量 | any | module、effective_hz、lag_ms、dropped、reason | 5000 ms |
| `user.marker` | 人工标记 | manual | label | 0 ms |
