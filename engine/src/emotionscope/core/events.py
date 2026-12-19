from __future__ import annotations
from dataclasses import dataclass, field

from ..contracts import SignalEvent


@dataclass(slots=True)
class Draft:
    topic: str
    start: int
    data: dict = field(default_factory=dict)
    end: int | None = None
    track: str | None = None
    source: str = "engine"
    quality: float | None = None
    status: str = "ok"
    reason: str | None = None
    key: str | None = None
    rev: int = 1

    def id(self, segment):
        if self.key:
            return self.key
        suffix = self.data.get("kind", self.data.get("module", ""))
        return f"{segment}:{self.topic}:{self.track or '-'}:{self.start}:{suffix}"

    def event(self, session_id, segment, seq):
        return SignalEvent(
            session_id=session_id,
            segment_id=segment,
            seq=seq,
            event_id=self.id(segment),
            topic=self.topic,
            track_id=self.track,
            start_ms=self.start,
            end_ms=self.start if self.end is None else self.end,
            data=self.data,
            status=self.status,
            reason=self.reason,
            quality=self.quality,
            source=self.source,
            rev=self.rev,
        )


def quality(at, module, reason, hz=0, lag=0, dropped=0, status="gap", **extra):
    return Draft(
        "system.quality",
        at,
        dict(
            module=module,
            effective_hz=round(hz, 3),
            lag_ms=max(0, round(lag)),
            dropped=dropped,
            reason=reason,
            **extra,
        ),
        status=status,
        reason=reason,
        source="monitor",
    )
