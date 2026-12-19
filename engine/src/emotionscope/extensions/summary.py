"""Reserved, opt-in summary contract. No provider ships with EmotionScope 0.1."""

from __future__ import annotations
from datetime import datetime
from typing import Literal, Protocol, Sequence, Self

from pydantic import Field, model_validator

from ..contracts import Id, Input, Output, Payloads, ServiceError, Time


class SummaryRequest(Input):
    session_id: Id
    from_ms: Time
    to_ms: Time
    topics: list[str] = Field(min_length=1)
    purpose: str = Field(min_length=1, max_length=500)
    allowed_fields: list[str] = Field(min_length=1)
    policy: Literal["offline", "approved_export"] = "offline"

    @model_validator(mode="after")
    def validate_scope(self) -> Self:
        if self.from_ms >= self.to_ms or not set(self.topics) <= Payloads.keys():
            raise ValueError("请指定有效的区间和主题")
        return self


class Citation(Input):
    event_id: Id
    rev: int = Field(ge=1)
    start_ms: Time
    end_ms: Time

    @model_validator(mode="after")
    def validate_time(self) -> Self:
        if self.end_ms < self.start_ms:
            raise ValueError("引用结束时间必须不早于开始时间")
        return self


class Summary(Output):
    summary: str
    citations: list[Citation]
    provider_id: Id
    generated_at: datetime


class SummaryProvider(Protocol):
    """Receives permission-filtered, field-limited events, never file or device handles."""

    def summarize(self, request: SummaryRequest, events: Sequence[dict]) -> Summary: ...


def get_provider() -> SummaryProvider:
    raise ServiceError("PROVIDER_DISABLED", "尚未启用总结模型，原始分析结果不受影响。", 409)
