"""Public wire response types used by OpenAPI. Do not expose storage records here."""

from __future__ import annotations
from typing import Literal, Any

from .contracts import Id, Output, SignalEvent, Time


class Problem(Output):
    code: str
    message: str
    details: list[dict] = []
    retryable: bool = False


class ErrorBody(Output):
    error: Problem


class Meta(Output):
    watermark_seq: Time


class SnapshotMeta(Meta):
    at_ms: Time


class EventMeta(Meta):
    next_cursor: str | None


class Events(Output):
    data: list[SignalEvent]
    meta: EventMeta


class TurnMeta(EventMeta):
    algorithm: str
    edit_rev: Time


class Turn(Output):
    id: Id
    segment_id: Time
    stamp: str
    start_ms: Time
    end_ms: Time
    text: str
    speaker_id: str | None
    members: list[dict]
    metrics: dict[str, dict]
    question_id: str | None
    pair_status: Literal["candidate", "confirmed"] | None
    latency_ms: Time | None
    overlap_ms: Time | None
    contour: dict | None = None
    face_id: str | None = None
    face_ranges: list[list[Time]] | None = None


class Turns(Output):
    data: list[Turn]
    meta: TurnMeta


class Snapshot(Output):
    data: list[SignalEvent]
    meta: SnapshotMeta


class Marker(Output):
    data: SignalEvent


class Runtime(Output):
    version: str
    backend: Literal["cpu", "cuda", "gpu", "off"]
    reason: str | None = None
    batch_requested: int | None = None
    batch_limit: int | None = None
    batch_peak: int | None = None
    batch_runs: int | None = None
    batch_reductions: int | None = None
    batch_reason: str | None = None


class SessionView(Output):
    id: Id
    status: Literal[
        "queued", "preparing", "capturing", "running", "paused", "completed", "failed", "cancelled"
    ]
    modules: list[str]
    segment_id: Time
    created_ms: Time
    duration_ms: Time
    progress_ms: Time
    watermark_seq: Time
    backend: dict[str, Runtime]
    error: Problem | None = None
    dropped: int = 0


class Session(Output):
    data: SessionView


class Cursor(Output):
    next_cursor: str | None


class Sessions(Output):
    data: list[SessionView]
    meta: Cursor


class AssetView(Output):
    asset_id: Id
    status: str
    kind: str
    channels: list[str]
    duration_ms: Time | None = None
    video: dict | None = None
    audio_tracks: list[dict]
    size_bytes: int | None = None
    progress: float | None = None
    error: Problem | None = None


class Asset(Output):
    data: AssetView


class DeviceView(Output):
    kind: str
    device_id: str
    name: str


class Devices(Output):
    data: list[DeviceView]


class ModuleView(Output):
    id: str
    available: bool
    label: str
    input: str
    description: str
    fields: list[str]
    ttl_ms: int
    backends: list[str]
    example: dict[str, Any]


class CapabilitiesView(Output):
    protocol: Literal[1]
    turn_review_v1: bool
    sources: list[str]
    modes: list[str]
    backends: list[str]
    permissions: list[str]
    modules: list[ModuleView]
    expires: float | None


class Capabilities(Output):
    data: CapabilitiesView
