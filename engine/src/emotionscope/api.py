"""Explicitly enabled loopback API. No listening socket exists in normal desktop operation."""

from __future__ import annotations
import asyncio
import json
import socket
import threading
import time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, FastAPI, Header, Query as Param, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.security import HTTPBearer
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError

from . import responses as wire
from .access import Tokens, Access, denied
from .contracts import Input, Control, MarkerRequest, ServiceError, SessionRequest, Query
from .export import lines


class FileImport(Input):
    kind: Literal["file"]
    path: str


class WebImport(Input):
    kind: Literal["web"]
    url: str
    network: Literal["fetch_only"]


def data(value, **meta):
    return {"data": value, **({"meta": meta} if meta else {})}


def failure(exc):
    return JSONResponse(
        {"error": exc.error},
        status_code=exc.status,
        headers={"Retry-After": "2"} if exc.error["retryable"] else {},
    )


def require_token(
    request: Request, credential=Depends(HTTPBearer(auto_error=False, scheme_name="Bearer"))
) -> Access:
    return request.app.state.tokens.verify(request.headers.get("authorization"))


Auth = Annotated[Access, Depends(require_token)]
Limit = Annotated[int, Param(ge=1, le=1000)]
Millis = Annotated[int, Param(ge=0)]


def filters(cap, topics):
    return cap.select([t.strip() for t in topics.split(",")] if topics else None)


def asset_view(item):
    return {
        k: item[k]
        for k in (
            "asset_id",
            "status",
            "kind",
            "duration_ms",
            "video",
            "audio_tracks",
            "channels",
            "size_bytes",
            "progress",
            "error",
        )
        if k in item
    }


def make_app(svc, tokens: Tokens):
    app = FastAPI(
        title="EmotionScope", version="1.0.0", docs_url=None, redoc_url=None, openapi_url=None
    )
    app.state.tokens = tokens

    @app.middleware("http")
    async def local_only(request, call_next):
        host = request.headers.get("host", "").split(":")[0]
        if host not in ("127.0.0.1", "localhost") or request.headers.get("origin"):
            return failure(ServiceError("LOCAL_ONLY", "仅允许本机客户端。", 403))
        if "token" in request.query_params or "access_token" in request.query_params:
            return failure(ServiceError("TOKEN_IN_URL", "令牌仅允许通过请求头传递。", 400))
        size = request.headers.get("content-length", "0")
        if (
            len(size) > 8
            or not size.isascii()
            or not size.isdigit()
            or int(size) > 1_048_576
            or request.headers.get("transfer-encoding")
        ):
            return failure(ServiceError("TOO_LARGE", "请求体过大。", 400))
        try:
            tokens.verify(request.headers.get("authorization"))
        except ServiceError as e:
            return failure(e)
        response = await call_next(request)
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.exception_handler(ServiceError)
    async def error(_, exc):
        return failure(exc)

    @app.exception_handler(ValidationError)
    @app.exception_handler(RequestValidationError)
    async def invalid(_, exc):
        return failure(
            ServiceError(
                "INVALID_REQUEST",
                "请检查参数、输入轨道和模块。",
                400 if any(err["type"] == "json_invalid" for err in exc.errors()) else 422,
                details=[
                    {"field": ".".join(map(str, err["loc"])), "reason": err["type"]}
                    for err in exc.errors()[:10]
                ],
            )
        )

    api = APIRouter(
        prefix="/api/v1",
        responses={
            code: {"model": wire.ErrorBody}
            for code in (400, 401, 403, 404, 409, 410, 422, 429, 500, 503)
        },
    )

    @api.get("/capabilities", responses={200: {"model": wire.Capabilities}})
    def capabilities(cap: Auth):
        cap.require("read")
        return data(cap.filtered_caps(svc))

    @api.get("/devices", responses={200: {"model": wire.Devices}})
    def devices(cap: Auth, kind: str | None = None):
        cap.require("create")
        return data([d for d in svc.user_devices if not kind or d["kind"] == kind])

    @api.post(
        "/assets", status_code=201, responses={201: {"model": wire.Asset}, 202: {"model": wire.Asset}}
    )
    def add_asset(cap: Auth, body: FileImport | WebImport, response: Response):
        cap.require("create")
        if body.kind == "file":
            item = svc.import_file(cap.check_path(body.path))
        else:
            cap.require("fetch")
            from .sources.web import fetch

            item = fetch(svc, body.url, True)
            response.status_code = 202
        if cap.assets is not None:
            cap.assets.add(item["asset_id"])
        return data(asset_view(item))

    @api.get("/assets/{aid}", responses={200: {"model": wire.Asset}})
    def get_asset(cap: Auth, aid: str):
        cap.require("read")
        cap.asset(aid)
        return data(asset_view(svc.store.asset(aid)))

    @api.post("/sessions", status_code=202, responses={202: {"model": wire.Session}})
    def create(cap: Auth, body: SessionRequest, idempotency_key: str | None = Header(default=None)):
        return data(cap.create(svc, body, idempotency_key))

    @api.get("/sessions", responses={200: {"model": wire.Sessions}})
    def jobs(cap: Auth, status: str | None = None, limit: Limit = 200, cursor: str | None = None):
        cap.require("read")
        offset = 0
        if cursor:
            label, filter_status, offset = svc.store._decode(cursor)
            if label != cap.label or filter_status != status:
                raise ServiceError("INVALID_CURSOR", "查询条件已更改。")
        items = [
            cap.present(i)
            for i in svc.store.list_sessions(limit=0, status=status)
            if cap.sessions is None or i["id"] in cap.sessions
        ]
        page = items[offset : offset + limit]
        after = offset + len(page)
        return data(
            page,
            next_cursor=svc.store._encode([cap.label, status, after]) if after < len(items) else None,
        )

    @api.get("/sessions/{sid}", responses={200: {"model": wire.Session}})
    def status(cap: Auth, sid: str):
        cap.require("read", sid)
        return data(cap.present(svc.store.session(sid)))

    @api.patch("/sessions/{sid}", status_code=202, responses={202: {"model": wire.Session}})
    def control(cap: Auth, sid: str, body: Control):
        cap.require("control", sid)
        if body.action in {"clock", "select", "unselect"}:
            denied()
        return data(cap.present(svc.control(sid, body)))

    @api.get("/sessions/{sid}/snapshot", responses={200: {"model": wire.Snapshot}})
    def snapshot(
        cap: Auth,
        sid: str,
        topics: str | None = None,
        track_id: str | None = None,
        segment_id: int | None = None,
        at_ms: Millis | None = None,
    ):
        cap.require("read", sid)
        return svc.store.snapshot(sid, at_ms, filters(cap, topics), track_id, segment_id)

    @api.get("/sessions/{sid}/turns", responses={200: {"model": wire.Turns}})
    def turns(
        cap: Auth,
        sid: str,
        segment_id: Millis = 0,
        from_ms: Millis = 0,
        to_ms: Millis | None = None,
        limit: Annotated[int, Param(ge=1, le=500)] = 100,
        cursor: str | None = None,
    ):
        """Complete utterances as of to_ms, including same-speaker comparisons and local corrections."""
        from .analysis.review import read

        return read(
            svc.store,
            sid,
            dict(segment_id=segment_id, from_ms=from_ms, to_ms=to_ms, limit=limit, cursor=cursor),
            cap,
        )

    @api.get("/sessions/{sid}/events", responses={200: {"model": wire.Events}})
    def events(
        cap: Auth,
        sid: str,
        topics: str | None = None,
        track_id: str | None = None,
        segment_id: int | None = None,
        from_ms: Millis = 0,
        to_ms: Millis | None = None,
        limit: Limit = 200,
        cursor: str | None = None,
    ):
        cap.require("read", sid)
        return svc.store.events(
            sid,
            Query(
                topics=filters(cap, topics),
                track_id=track_id,
                segment_id=segment_id,
                from_ms=from_ms,
                to_ms=to_ms,
                limit=limit,
                cursor=cursor,
            ),
        )

    @api.get(
        "/sessions/{sid}/stream",
        response_class=StreamingResponse,
        responses={200: {"content": {"text/event-stream": {}}}},
    )
    async def stream(
        request: Request,
        cap: Auth,
        sid: str,
        topics: str | None = None,
        after_seq: Millis = 0,
        max_hz: float = Param(30, gt=0, le=120),
        last_event_id: int | None = Header(default=None, ge=0),
        track_id: str | None = None,
        segment_id: int | None = None,
    ):
        cap.require("read", sid)
        allowed = filters(cap, topics)
        first = after_seq if last_event_id is None else last_event_id

        def read(seq):
            return svc.store.stream(sid, seq, allowed, track_id=track_id, segment_id=segment_id)

        initial = await asyncio.to_thread(read, first)

        async def subscribe():
            buf = initial
            heartbeat = time.monotonic()
            while not await request.is_disconnected():
                if cap.expires and time.time() >= cap.expires:
                    break
                for event in throttle(buf["data"], max_hz):
                    if cap.expires and time.time() >= cap.expires:
                        return
                    yield (
                        "id: "
                        + str(event["seq"])
                        + "\nevent: signal\ndata: "
                        + json.dumps(event, ensure_ascii=False, separators=(",", ":"))
                        + "\n\n"
                    )
                if not buf["meta"]["more"]:
                    info = svc.store.session(sid)
                    if (
                        info["status"] in ("completed", "failed", "cancelled")
                        and buf["meta"]["after_seq"] >= info["watermark_seq"]
                    ):
                        break
                    if time.monotonic() - heartbeat > 12:
                        yield ": keepalive\n\n"
                        heartbeat = time.monotonic()
                    await asyncio.sleep(min(0.25, 1 / max_hz))
                try:
                    buf = await asyncio.to_thread(read, buf["meta"]["after_seq"])
                except ServiceError as exc:
                    yield "event: reset\ndata: " + json.dumps({"code": exc.error["code"]}) + "\n\n"
                    return

        return StreamingResponse(subscribe(), media_type="text/event-stream")

    @api.post("/sessions/{sid}/markers", status_code=201, responses={201: {"model": wire.Marker}})
    def mark(cap: Auth, sid: str, body: MarkerRequest):
        cap.require("control", sid)
        cap.select(["user.marker"])
        return data(svc.marker(sid, body))

    @api.get(
        "/sessions/{sid}/export",
        response_class=StreamingResponse,
        responses={200: {"content": {"text/csv": {}, "application/x-ndjson": {}}}},
    )
    def export(
        cap: Auth,
        sid: str,
        format: Literal["csv", "jsonl"] = "jsonl",
        topics: str | None = None,
        track_id: str | None = None,
        segment_id: int | None = None,
        from_ms: Millis = 0,
        to_ms: Millis | None = None,
    ):
        cap.require("export", sid)
        q = Query(
            topics=filters(cap, topics),
            track_id=track_id,
            segment_id=segment_id,
            from_ms=from_ms,
            to_ms=to_ms,
            limit=1000,
        )
        svc.store.session(sid)
        if format == "csv" and len(q.topics) != 1:
            raise ServiceError("SINGLE_TOPIC", "CSV 需要选择一个主题。")

        def requested():
            for line in lines(svc.store, sid, q, format):
                if cap.expires and time.time() >= cap.expires:
                    break
                yield line

        return StreamingResponse(
            requested(),
            media_type="text/csv" if format == "csv" else "application/x-ndjson",
            headers={"Content-Disposition": 'attachment; filename="emotionscope.' + format + '"'},
        )

    @api.delete("/sessions/{sid}", status_code=204)
    def delete(cap: Auth, sid: str):
        cap.require("delete", sid)
        svc.delete(sid)
        return Response(status_code=204)

    app.include_router(api)
    return app


def throttle(events, hz):
    selected = {}
    for item in events:
        if (
            item["topic"] in ("face.pose", "face.shape", "face.mesh", "face.au", "face.box")
            and item["status"] == "ok"
            and item["rev"] == 1
        ):
            key = (
                item["topic"],
                item["track_id"],
                item["segment_id"],
                int(item["start_ms"] * hz / 1000),
            )
        else:
            key = item["seq"]
        selected[key] = item
    return sorted(selected.values(), key=lambda event: event["seq"])


class LocalAPI:
    def __init__(self, svc):
        self.svc = svc
        self.tokens = Tokens()
        self.server = None
        self.thread = None
        self.port = None

    def start(self, port, **grant):
        import uvicorn

        if self.server:
            self.stop()
        if not 1024 <= port <= 65535:
            raise ServiceError("PORT_INVALID", "端口应为 1024 到 65535。")
        token = self.tokens.issue(**grant)
        sock = socket.socket()
        try:
            sock.bind(("127.0.0.1", port))
        except OSError as exc:
            sock.close()
            self.tokens.revoke()
            raise ServiceError("PORT_BUSY", "本机端口已占用，请换一个端口。", 409) from exc
        config = uvicorn.Config(
            make_app(self.svc, self.tokens),
            host="127.0.0.1",
            port=port,
            access_log=False,
            log_config=None,
            log_level="critical",
            proxy_headers=False,
            timeout_graceful_shutdown=1,
            ws="none",
        )
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, kwargs={"sockets": [sock]}, daemon=True)
        self.thread.start()
        deadline = time.monotonic() + 4
        while not self.server.started:
            if time.monotonic() > deadline or not self.thread.is_alive():
                sock.close()
                self.stop()
                raise ServiceError("HTTP_START_FAILED", "本机 API 无法启动。", 503)
            time.sleep(0.02)
        self.port = port
        expires = self.tokens.items[token].expires
        self.timer = threading.Timer(
            max(0.01, expires - time.time()), self._expire, args=(self.server,)
        )
        self.timer.daemon = True
        self.timer.start()
        return dict(port=port, token=token, expires=expires)

    def _expire(self, server):
        if server is self.server:
            self.port = None
            self.tokens.revoke()
            server.should_exit = True

    def stop(self):
        if getattr(self, "timer", None):
            self.timer.cancel()
        self.tokens.revoke()
        if self.server:
            self.server.should_exit = True
            self.thread.join(timeout=3)
            self.server = None
            self.port = None
