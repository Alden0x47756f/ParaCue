"""Explicit least-privilege access to session views. No external client receives a media path."""

from __future__ import annotations

import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path

from .contracts import ServiceError, Payloads
from .settings import local_path

RIGHTS = {
    "read",
    "create",
    "control",
    "export",
    "delete",
    "transcript",
    "mesh",
    "fetch",
    "notes",
    "turns",
}
TURN_TOPICS = {
    "speech.text",
    "audio.expression",
    "audio.vad",
    "audio.prosody",
    "system.quality",
    "face.box",
}
BASIC = {
    "face.expression",
    "face.action",
    "audio.vad",
    "audio.prosody",
    "audio.expression",
    "state.expression",
    "system.quality",
}


def denied():
    raise ServiceError("FORBIDDEN", "当前客户端没有此权限。", 403)


@dataclass
class Access:
    permissions: set[str] = field(default_factory=lambda: {"read"})
    topics: set[str] = field(default_factory=lambda: set(BASIC))
    sessions: set[str] | None = None
    assets: set[str] | None = None
    roots: tuple[Path, ...] = ()
    expires: float = 0
    label: str = "client"

    def require(self, right, sid=None):
        if self.expires and time.time() >= self.expires:
            raise ServiceError("EXPIRED", "临时授权已到期。", 401)
        if right not in self.permissions:
            denied()
        if sid is not None and self.sessions is not None and sid not in self.sessions:
            denied()

    def allowed(self):
        result = self.topics & Payloads.keys()
        for k, scope in (
            ("speech.text", "transcript"),
            ("face.mesh", "mesh"),
            ("user.marker", "notes"),
        ):
            if scope not in self.permissions:
                result.discard(k)
        return result

    def select(self, topics):
        allowed = self.allowed()
        if topics is None:
            return sorted(allowed)
        if not set(topics) <= allowed:
            denied()
        return sorted(set(topics))

    def require_turns(self, sid):
        self.require("read", sid)
        self.require("turns", sid)
        self.select(TURN_TOPICS)

    def check_path(self, name):
        path = local_path(name)
        if not any(root == path or root in path.parents for root in self.roots):
            denied()
        return path

    def asset(self, aid):
        if self.assets is not None and aid not in self.assets:
            denied()

    def present(self, session):
        # Do not reveal source names, private filenames, transcript settings or disabled module output.
        public = {
            k: session[k]
            for k in (
                "id",
                "status",
                "created_ms",
                "duration_ms",
                "progress_ms",
                "elapsed_ms",
                "segment_id",
                "speed",
                "watermark_seq",
                "coverage",
                "dropped",
                "config_version",
                "vision_hz",
                "ended_ms",
            )
            if k in session
        }
        public["modules"] = [t for t in session["modules"] if t in self.allowed()]
        if session.get("error"):
            public["error"] = {**session["error"], "details": []}
        public["backend"] = {
            k: {
                field: value
                for field, value in v.items()
                if field
                in (
                    "backend",
                    "reason",
                    "version",
                    "batch_requested",
                    "batch_limit",
                    "batch_peak",
                    "batch_runs",
                    "batch_reductions",
                    "batch_reason",
                )
            }
            for k, v in session.get("backend", {}).items()
            if k in {"mediapipe", "pyfeat", "yunet"}
            and any(x.startswith("face.") for x in public["modules"])
            or k == "body"
            and any(t in {"body.action", "body.motion"} for t in public["modules"])
            or k in {"sensevoice", "silero"}
            and any(x.startswith(("audio.", "speech.")) for x in public["modules"])
        }
        return public

    def create(self, svc, req, key=None):
        from .contracts import AssetRef

        self.require("create")
        if not isinstance(req.source, AssetRef) or req.follow_player:
            denied()
        self.asset(req.source.asset_id)
        self.select(req.modules)
        if req.retention.transcript:
            self.require("transcript")
        if req.retention.mesh:
            self.require("mesh")
        info = svc.create(req, self.label, key)
        if self.sessions is not None:
            self.sessions.add(info["id"])
        return self.present(info)

    def filtered_caps(self, svc):
        caps = svc.capabilities()
        return dict(
            protocol=1,
            turn_review_v1="turns" in self.permissions and TURN_TOPICS <= self.allowed(),
            modes=caps["modes"],
            sources=["file"] + (["web"] if "fetch" in self.permissions else []),
            modules=[c for c in caps["modules"] if c["id"] in self.allowed()],
            permissions=sorted(self.permissions),
            backends=caps["backends"],
            expires=self.expires or None,
        )


class Tokens:
    def __init__(self):
        self.items = {}

    def issue(self, *, permissions=("read",), topics=None, sessions=(), assets=(), roots=(), ttl=900):
        token = secrets.token_urlsafe(32)
        expiry = time.time() + max(1, min(int(ttl), 3600))
        self.items[token] = Access(
            set(permissions) & RIGHTS,
            set(topics if topics is not None else BASIC),
            None if sessions is None else set(sessions),
            None if assets is None else set(assets),
            tuple(local_path(p) for p in roots),
            expiry,
            secrets.token_hex(8),
        )
        return token

    def verify(self, header):
        if header and header.startswith("Bearer "):
            raw = header[7:]
            if raw.isascii():
                for key, cap in list(self.items.items()):
                    if secrets.compare_digest(raw, key) and time.time() < cap.expires:
                        return cap
        raise ServiceError("UNAUTHORIZED", "请提供有效的临时令牌。", 401)

    def revoke(self):
        for grant in self.items.values():
            grant.expires = 1
        self.items.clear()
