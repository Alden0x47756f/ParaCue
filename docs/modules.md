# ParaCue 输出主题

[命令行批处理](使用说明.md#命令行批处理) · [事件结构](event.schema.json) · [HTTP 接口](openapi.json) · [全部主题](#主题与字段)

说这句话时，嘴角有没有上扬？用 `speech.text` 找到原话的起止时间，再查同一连续段内与它重叠的 `face.action`，筛选 `data.kind` 为 `mouth_corner_raise` 的记录。动作的 `track_id` 指向人脸，转写的 `data.speaker_id` 标记发言人。多人同框时，先[核对发言人和人脸](使用说明.md#校订一句话)。

## 选择输出

[授予命令行权限](使用说明.md#命令行批处理)后，用 `--channels` 选输入通道，用 `--modules` 选要写进结果的主题。多个值用英文逗号分隔。

| 要查的内容 | `--channels` | `--modules` |
| --- | --- | --- |
| 表情分数和动作单元 | `visual` | `face.box,face.expression,face.au` |
| 哪句话里出现了眨眼、点头或嘴角上扬 | `visual,audio` | `face.box,face.action,audio.vad,speech.text` |
| 托腮持续了多久，手臂移动有多快 | `visual` | `face.box,body.action,body.motion` |
| 说话时的音高、能量和停顿 | `audio` | `audio.vad,audio.prosody` |

表情分类和动作单元需要 Py-Feat。批处理要保存字幕，还需授予「转写」权限并加上 `--save-transcript`。

## 按时间读取事件

转写从草稿变成定稿、动作持续时间延长时，程序会修订已有记录。直接数输出行会重复计数。

1. **合并修订。** 按 `session_id` 和 `event_id` 分组，保留 `rev` 最大的一条。修订号相同时取 `seq` 较大的一条。
2. **检查状态。** `status` 为 `ok` 时读 `data`。遇到 `unavailable`、`ambiguous`、`gap` 或 `warming_up` 时读 `reason`，例如 `face_lost` 表示人脸跟踪中断。
3. **定位时间。** 用 `segment_id` 区分连续段。`start_ms` 和 `end_ms` 从原片起点开始计时，单位为毫秒。区间包含起点，排除终点。两者相同表示点事件，查询快照时按[点值有效期](#主题与字段)取值。

仓库的 `tests/fixtures/session.jsonl` 里有两条转写记录，事件编号都是 `e3`。第 1 版只识别出“我想”。保留第 2 版后，把这句完整的转写与嘴角上扬事件 `e2` 放到同一条时间轴上看。

| 事件 | 开始（ms） | 结束（ms） | 12,400 ms 快照 | 12,540 ms 快照 |
| --- | ---: | ---: | --- | --- |
| `e3` 转写，第 2 版 | 11,500 | 12,800 | 我想再看一遍。 | 我想再看一遍。 |
| `e2` 嘴角上扬 | 12,280 | 12,540 | 到达峰值 | 动作已结束 |

## 主题与字段

表里的字段都在事件的 `data` 内。`any` 表示输入可来自任一通道，`manual` 表示人工添加。点值有效期为 0 ms 时，只在采样时刻命中。区间事件按自身的起止时间查询。

| 主题 | 读数 | 必需输入 | 字段 | 点值有效期 |
| --- | --- | --- | --- | ---: |
| `face.box` | 人脸框 | `visual` | `xywh`、`det_score` | 220 ms |
| `face.mesh` | 人脸网格 | `visual` | `points`、`layout` | 220 ms |
| `face.shape` | 形状权重 | `visual` | `weights` | 220 ms |
| `face.au` | 动作单元 | `visual` | `values`、`scale` | 500 ms |
| `face.pose` | 人脸姿态 | `visual` | `yaw_deg`、`pitch_deg`、`roll_deg` | 220 ms |
| `face.expression` | 面部表情 | `visual` | `scores`、`top`、`valence`、`arousal`、`temporal`、`dynamics` | 500 ms |
| `face.action` | 面部动作 | `visual` | `kind`、`peak_ms`、`strength`、`evidence` | 0 ms |
| `body.action` | 肢体动作 | `visual` | `kind`、`samples` | 0 ms |
| `body.motion` | 手臂运动速度 | `visual` | `from_ms`、`arm_speed`、`joints` | 350 ms |
| `audio.vad` | 语音活动 | `audio` | `speech`、`p_speech` | 220 ms |
| `audio.prosody` | 韵律特征 | `audio` | `f0_hz`、`rms_dbfs`、`pause_ms`、`spectral_ratio_db` | 220 ms |
| `audio.expression` | 语音表情 | `audio` | `label`、`score`、`events`、`speaker_id`、`solo_ms` | 0 ms |
| `speech.text` | 语音文本 | `audio` | `text`、`language`、`final`、`speaker_id` | 0 ms |
| `state.expression` | 综合表情 | `any` | `top`、`scores`、`basis`、`attribution`、`conflict` | 500 ms |
| `system.quality` | 系统质量 | `any` | `module`、`effective_hz`、`lag_ms`、`dropped`、`reason` | 5000 ms |
| `user.marker` | 人工标记 | `manual` | `label` | 0 ms |
