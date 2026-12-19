"""Wire contracts. Media timestamps are integer milliseconds and ranges are half-open."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Iterable, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    FiniteFloat,
    model_validator,
)

Unit = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
SignedUnit = Annotated[float, Field(ge=-1, le=1, allow_inf_nan=False)]
Time = Annotated[int, Field(ge=0, le=9_007_199_254_740_991)]
Rate = Annotated[float, Field(gt=0, le=120, allow_inf_nan=False)] | Literal["native"]
Id = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9_.:-]+$")]


def _batch_int(value):
    if type(value) is not int:
        raise ValueError("并行帧数必须是整数")
    return value


BodyModel = Literal["classic", "temporal", "temporal_filtered"]
BatchSize = Annotated[Literal[1, 2, 4, 8, 16, 32, 64], BeforeValidator(_batch_int)]


class Output(BaseModel):
    model_config = ConfigDict(extra="allow", allow_inf_nan=False)


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)


Backend = Literal["auto", "mixed", "cpu"]
ComputeDevice = Literal["cuda", "cpu"]


class Devices(Input):
    """Mixed-mode preferences. Global policies override, never erase these choices."""

    decoder: ComputeDevice = "cuda"
    yunet: ComputeDevice = "cuda"
    pyfeat: ComputeDevice = "cuda"
    mediapipe: ComputeDevice = "cpu"
    sface: ComputeDevice = "cpu"
    silero: ComputeDevice = "cpu"
    pyannote: ComputeDevice = "cpu"
    campplus: ComputeDevice = "cpu"


def wants_gpu(config, model):
    if config.backend != "mixed":
        return config.backend == "auto"
    if model == "sensevoice":
        return config.speech_backend != "cpu"
    return getattr(config.devices, model) == "cuda"


class Box(Output):
    xywh: list[Unit] = Field(min_length=4, max_length=4)
    det_score: Unit | None

    @model_validator(mode="after")
    def edges(self) -> Self:
        x, y, w, h = self.xywh
        if w <= 0 or h <= 0 or x + w > 1.00001 or y + h > 1.00001:
            raise ValueError("人脸框超出画面")
        return self


class Mesh(Output):
    points: list[tuple[Unit, Unit, FiniteFloat]] = Field(min_length=1, max_length=4096)
    layout: str


class Shape(Output):
    weights: dict[str, Unit]


class AU(Output):
    values: dict[str, Annotated[float, Field(ge=0, le=5)]]
    scale: Literal["probability", "intensity_0_5"]

    @model_validator(mode="after")
    def bounds(self) -> Self:
        if self.scale == "probability" and any(x > 1 for x in self.values.values()):
            raise ValueError("概率越界")
        return self


class Pose(Output):
    yaw_deg: FiniteFloat
    pitch_deg: FiniteFloat
    roll_deg: FiniteFloat


class Distribution(Output):
    scores: dict[str, Unit]
    top: str | None

    @model_validator(mode="after")
    def check_distribution(self) -> Self:
        if self.scores and (
            abs(sum(self.scores.values()) - 1) > 0.001
            or self.scores.get(self.top, -1) < max(self.scores.values()) - 1e-6
        ):
            raise ValueError("分布未归一化或首项与概率不符")
        return self


class TemporalExpression(Distribution):
    model: Literal["conv16-v1"]
    from_ms: Time
    to_ms: Time
    top: str

    @model_validator(mode="after")
    def check_window(self) -> Self:
        if not 0 < self.to_ms - self.from_ms <= 4000:
            raise ValueError("时序表情窗口无效")
        if set(self.scores) != {"angry", "disgust", "fear", "happy", "neutral", "sad"}:
            raise ValueError("时序表情类别不完整")
        return self


class FaceDynamics(Output):
    """A short causal window. These are clip-model inputs, separate from the default readout."""

    model: Literal["deep32-anchored-v1"]
    from_ms: Time
    to_ms: Time
    scores: dict[str, Unit]
    smile: Unit
    direction: list[Unit] = Field(min_length=3, max_length=3)
    adjusted_smile: Unit

    @model_validator(mode="after")
    def check_window(self) -> Self:
        if not 680 <= self.to_ms - self.from_ms < 5000:
            raise ValueError("片段表情窗口无效")
        if set(self.scores) != {"angry", "disgust", "fear", "happy", "neutral", "sad"}:
            raise ValueError("片段表情类别不完整")
        if abs(sum(self.scores.values()) - 1) > 0.001 or abs(sum(self.direction) - 1) > 0.001:
            raise ValueError("片段表情分数未归一化")
        return self


class Expression(Distribution):
    top: str
    valence: SignedUnit | None = None
    arousal: SignedUnit | None = None
    temporal: TemporalExpression | None = None
    dynamics: FaceDynamics | None = None


class Action(Output):
    kind: str
    peak_ms: Time
    strength: Unit
    evidence: list[str] = Field(min_length=1)


class BodyAction(Output):
    kind: Literal["arms_folded", "hand_at_chin", "hand_at_cheek", "hand_at_mouth", "hand_near_face"]
    samples: int = Field(ge=3)


class BodyMotion(Output):
    """Magnitude only. The current event time ends the measurement interval."""

    model_config = ConfigDict(extra="forbid", strict=True)
    from_ms: Time
    arm_speed: FiniteFloat = Field(ge=0)
    joints: int = Field(ge=1, le=4)


class Vad(Output):
    speech: bool
    p_speech: Unit


class Prosody(Output):
    f0_hz: Annotated[FiniteFloat, Field(gt=0)] | None
    rms_dbfs: FiniteFloat | None
    pause_ms: Time
    spectral_ratio_db: FiniteFloat | None = None


SpeakerId = Annotated[str, Field(pattern=r"^s[1-9][0-9]{0,5}$")]


class SpeakerEdit(Input):
    speaker_id: SpeakerId
    name: str = Field(max_length=32, pattern=r"^[^\x00-\x1f\x7f]*$")


class Voice(Output):
    speaker_id: SpeakerId | None = None
    label: str
    score: Unit | None
    events: list[str]
    solo_ms: list[Annotated[list[Time], Field(min_length=2, max_length=2)]] | None = None


class Transcript(Output):
    speaker_id: SpeakerId | None = None
    text: str
    language: str
    final: bool


class State(Distribution):
    basis: list[Id]
    attribution: Literal["unknown", "confirmed_single", "visual", "audio"]
    conflict: bool


class Quality(Output):
    module: str
    effective_hz: Annotated[float, Field(ge=0)]
    lag_ms: Time
    dropped: Time
    reason: str | None = None


class Marker(Output):
    label: str = Field(min_length=1, max_length=160)


Payloads: dict[str, type[Output]] = {
    "face.box": Box,
    "face.mesh": Mesh,
    "face.shape": Shape,
    "face.au": AU,
    "face.pose": Pose,
    "face.expression": Expression,
    "face.action": Action,
    "body.action": BodyAction,
    "body.motion": BodyMotion,
    "audio.vad": Vad,
    "audio.prosody": Prosody,
    "audio.expression": Voice,
    "speech.text": Transcript,
    "state.expression": State,
    "system.quality": Quality,
    "user.marker": Marker,
}
Ttl = {
    "face.expression": 500,
    "state.expression": 500,
    "face.au": 500,
    "face.action": 0,
    "body.action": 0,
    "body.motion": 350,
    "user.marker": 0,
    "speech.text": 0,
    "audio.expression": 0,
    "system.quality": 5000,
}


@lru_cache(maxsize=1)
def manifests() -> dict[str, dict]:
    base = Path(__file__).parent / "modules"
    return {k: json.loads((base / k / "manifest.json").read_text(encoding="utf8")) for k in Payloads}


class SignalEvent(Output):
    v: Literal[1] = 1
    session_id: Id
    segment_id: Time = 0
    seq: int = Field(ge=1)
    event_id: Id
    rev: int = Field(ge=1, default=1)
    topic: str
    track_id: Id | None
    start_ms: Time
    end_ms: Time
    status: Literal["ok", "unavailable", "ambiguous", "gap", "warming_up"]
    reason: str | None = None
    quality: Unit | None
    source: str
    data: dict[str, Any]

    @model_validator(mode="after")
    def check(self) -> Self:
        if self.end_ms < self.start_ms:
            raise ValueError("结束时间早于开始时间")
        if self.status != "ok" and not self.reason:
            raise ValueError("缺失的结果应说明原因")
        if self.status == "ok":
            if self.topic in Payloads:
                payload = Payloads[self.topic].model_validate(self.data)
                # The mesh schema already validates every coordinate as a finite
                # number. Avoid serializing all 1,434 of them just to discard JSON.
                if (
                    isinstance(payload, Mesh)
                    and not self.model_extra
                    and not payload.model_extra
                    and isinstance(self.data["points"], list)
                ):
                    return self
                if isinstance(payload, Action) and not (self.start_ms <= payload.peak_ms < self.end_ms):
                    raise ValueError("动作峰值越界")
                if isinstance(payload, BodyAction) and (
                    not self.track_id or self.end_ms <= self.start_ms
                ):
                    raise ValueError("肢体动作需要关联的人脸轨迹和有效时段")
                if isinstance(payload, BodyMotion) and (
                    not self.track_id
                    or self.end_ms != self.start_ms
                    or not 0 < self.start_ms - payload.from_ms <= 450
                ):
                    raise ValueError("手臂运动速度需要同一人脸轨迹的连续采样")
                if (
                    isinstance(payload, Expression)
                    and payload.temporal
                    and payload.temporal.to_ms != self.start_ms
                ):
                    raise ValueError("时序表情与单帧时间不一致")
                if (
                    isinstance(payload, Expression)
                    and payload.dynamics
                    and payload.dynamics.to_ms != self.start_ms
                ):
                    raise ValueError("片段表情与单帧时间不一致")
                if isinstance(payload, Voice) and payload.solo_ms:
                    last = self.start_ms
                    for start, end in payload.solo_ms:
                        if not last <= start < end <= self.end_ms:
                            raise ValueError("独说区间重叠或超出语音范围")
                        last = end
        if self.model_extra or self.topic not in Payloads or self.data:
            json.dumps([self.data, self.model_extra], allow_nan=False)
        return self


def latest(events: Iterable[SignalEvent]) -> list[SignalEvent]:
    rows = {}
    for item in events:
        key = (item.session_id, item.event_id)
        if key not in rows or (rows[key].rev, rows[key].seq) < (item.rev, item.seq):
            rows[key] = item
    return sorted(rows.values(), key=lambda item: (item.start_ms, item.event_id))


def overlaps(item: SignalEvent, start: int, end: int) -> bool:
    return item.start_ms < end and (item.end_ms > start or item.start_ms == item.end_ms == start)


def snapshot(
    events: Iterable[SignalEvent], at_ms: int, segment_id: int | None = None
) -> list[SignalEvent]:
    rows = {}
    intervals = []
    for item in latest(events):
        if item.start_ms > at_ms or (segment_id is not None and segment_id != item.segment_id):
            continue
        if item.start_ms == item.end_ms:
            if at_ms - item.start_ms <= Ttl.get(item.topic, 220):
                if item.topic == "user.marker":
                    intervals.append(item)
                    continue
                key = (item.topic, item.track_id, item.source if item.topic == "system.quality" else "")
                if key not in rows or (item.start_ms, item.seq) > (rows[key].start_ms, rows[key].seq):
                    rows[key] = item
        elif item.end_ms > at_ms:
            intervals.append(item)
    return sorted([*rows.values(), *intervals], key=lambda e: e.seq)


class Device(Input):
    kind: Literal["mic", "loopback", "process"]
    device_id: str = Field(min_length=1, max_length=512)


class Rect(Input):
    x: int = Field(ge=0, le=65535)
    y: int = Field(ge=0, le=65535)
    w: int = Field(gt=0, le=16384)
    h: int = Field(gt=0, le=16384)


class ROI(Input):
    kind: Literal["roi"]
    rect_px: Rect
    display_id: str
    audio: Device | None = None


class Camera(Input):
    kind: Literal["camera"]
    device_id: str
    audio: Device | None = None


class AssetRef(Input):
    kind: Literal["asset"]
    asset_id: Id
    audio_track: int = Field(ge=0, default=0)


class Sampling(Input):
    vision_hz: Rate = 30.0
    expression_hz: Rate = 10.0
    optical_flow: bool = True


class Range(Input):
    from_ms: Time = 0
    to_ms: Time | None = None

    @model_validator(mode="after")
    def order(self) -> Self:
        if self.to_ms is not None and self.from_ms >= self.to_ms:
            raise ValueError("请选择有效时间范围")
        return self


class Retention(Input):
    signals: bool = True
    media: bool = False
    transcript: bool = False
    allow_spool: bool = False
    mesh: bool = False


def _valid_region(value):
    x, y, w, h = value
    if w <= 0 or h <= 0 or x + w > 1 + 1e-9 or y + h > 1 + 1e-9 or x >= 1 or y >= 1:
        raise ValueError("框选区域须在画面内，宽高须大于零")
    return value


VisualRegion = Annotated[list[Unit], Field(min_length=4, max_length=4), AfterValidator(_valid_region)]


def in_region(region: VisualRegion | None, point: list[float]) -> bool:
    if region is None:
        return True
    x, y, w, h = region
    return x <= point[0] <= x + w and y <= point[1] <= y + h


class SessionRequest(Input):
    source: Annotated[AssetRef | Device | ROI | Camera, Field(discriminator="kind")]
    channels: list[Literal["visual", "audio"]] = Field(min_length=1, max_length=2)
    mode: Literal["batch", "live"]
    modules: list[str] = Field(min_length=1, max_length=32)
    sampling: Sampling = Field(default_factory=Sampling)
    range: Range = Field(default_factory=Range)
    retention: Retention = Field(default_factory=Retention)
    subject: Literal["single", "multi"] = "single"
    attribution: Literal["unknown", "confirmed_single"] = "unknown"
    backend: Backend = "auto"
    devices: Devices = Field(default_factory=Devices)
    vision: Literal["hybrid", "mediapipe", "pyfeat"] = "pyfeat"
    # Stored pre-v4 sessions never carried a model name. Resuming them must keep the original rules.
    body_model: BodyModel = Field(
        default_factory=lambda: "classic",
        description="仅在开启 body.action 时生效。新建分析省略此项时沿用设置，旧会话缺省时使用原版规则。",
    )
    gpu_batch: BatchSize | None = None
    speech_backend: Literal["auto", "cpu", "cuda"] | None = None
    follow_player: bool = False
    selected_point: list[Unit] | None = Field(default=None, min_length=2, max_length=2)
    visual_region: VisualRegion | None = None

    @model_validator(mode="after")
    def check_source(self) -> Self:
        if self.visual_region and (
            not isinstance(self.source, AssetRef) or "visual" not in self.channels
        ):
            raise ValueError("画面框选需要带画面的文件")
        if self.selected_point and not in_region(self.visual_region, self.selected_point):
            raise ValueError("请在框选区域内选择人脸")
        if self.subject == "multi" and (self.selected_point or self.attribution != "unknown"):
            raise ValueError("多人分析不能预设单人锁定或将声音归给所有人")
        if len(set(self.channels)) != len(self.channels) or len(set(self.modules)) != len(self.modules):
            raise ValueError("请移除重复通道或模块")
        if not set(self.modules) <= Payloads.keys():
            raise ValueError("未知的分析模块")
        for topic in self.modules:
            if topic.startswith(("face.", "body.")) and "visual" not in self.channels:
                raise ValueError("面部和肢体分析需要画面")
            if topic == "body.action" and "face.box" not in self.modules:
                raise ValueError("肢体动作需要人脸跟踪")
            if topic == "body.motion" and "body.action" not in self.modules:
                raise ValueError("手臂运动速度需要同时开启肢体动作")
            if topic.startswith(("audio.", "speech.")) and "audio" not in self.channels:
                raise ValueError("声音分析需要音轨")
        if isinstance(self.source, Device) and self.channels != ["audio"]:
            raise ValueError("音频设备只能采集声音")
        if isinstance(self.source, (ROI, Camera)):
            if "visual" not in self.channels or (self.source.audio is not None) != (
                "audio" in self.channels
            ):
                raise ValueError("音频来源和已选通道不匹配")
        if not isinstance(self.source, AssetRef):
            if self.range.from_ms or self.range.to_ms is not None or self.follow_player:
                raise ValueError("实时来源不支持文件选区和播放器时钟")
            if (
                self.mode == "live"
                and self.retention.allow_spool
                and not (self.retention.media and self.retention.signals)
            ):
                raise ValueError("实时录制需要保留本次会话与媒体")
            if self.mode == "batch" and not self.retention.allow_spool:
                raise ValueError("后台处理实时源需允许暂存录制")
            if self.retention.media and not self.retention.allow_spool:
                raise ValueError("保留录制需明确允许写入")
        if self.vision == "mediapipe" and {"face.au", "face.expression"} & set(self.modules):
            raise ValueError("需要 Py-Feat 才能输出表情分类和 AU")
        return self


class Control(Input):
    action: Literal[
        "pause",
        "resume",
        "finish",
        "cancel",
        "seek",
        "clock",
        "select",
        "unselect",
        "parallel",
        "region",
    ]
    gpu_batch: BatchSize | None = None
    at_ms: Time | None = None
    point: list[Unit] | None = Field(default=None, min_length=2, max_length=2)
    visual_region: VisualRegion | None = None

    @model_validator(mode="after")
    def target(self) -> Self:
        if (self.action == "parallel") != (self.gpu_batch is not None):
            raise ValueError("请为并行设置选择有效的帧数")
        if self.action in {"seek", "clock", "region"} and self.at_ms is None:
            raise ValueError("缺少定位时间")
        if self.action != "region" and self.visual_region is not None:
            raise ValueError("请使用画面框选操作调整区域")
        if self.action == "select" and self.point is None:
            raise ValueError("请指定人脸位置")
        return self


class MarkerRequest(Input):
    at_ms: Time
    segment_id: Time = 0
    label: str = Field(min_length=1, max_length=160)
    track_id: Id | None = None


class Query(Input):
    topics: list[str] | None = None
    track_id: Id | None = None
    segment_id: Time | None = None
    from_ms: Time = 0
    to_ms: Time | None = None
    limit: int = Field(default=200, ge=1, le=1000)
    cursor: str | None = Field(default=None, max_length=1400)

    @model_validator(mode="after")
    def time_range(self) -> Self:
        if self.to_ms is not None and self.from_ms >= self.to_ms:
            raise ValueError("结束时间应晚于开始时间")
        if self.topics is not None and not set(self.topics) <= Payloads.keys():
            raise ValueError("未知的主题")
        return self


class ServiceError(Exception):
    def __init__(
        self, code: str, message: str, status: int = 400, retryable: bool = False, details=None
    ):
        self.status = status
        self.error = dict(code=code, message=message, details=details or [], retryable=retryable)
        super().__init__(message)
