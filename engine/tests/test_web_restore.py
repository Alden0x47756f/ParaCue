"""Web reattachment via the desktop RPC. No network, analysis or real sessions."""

import json
import subprocess
import wave
from io import BytesIO
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest

from emotionscope.api import asset_view
from emotionscope.commands import Commands
from emotionscope.contracts import ServiceError
from emotionscope.service import SessionService
from emotionscope.settings import Settings, ffmpeg
from emotionscope.sources import web
from emotionscope.sources.file import fingerprint

PAGE = "https://example.org/video/abc?p=2&private=do-not-log"


class Worker:
    """Only replace the disposable fetch-worker. Probe real synthetic media."""

    def __init__(self, cfg, args, *, cwd, **kwargs):
        assert args[-1] == "fetch-worker" and PAGE not in args
        self.cfg = cfg
        self.folder = cwd
        self.stdin = BytesIO()
        self.stdin.close = lambda: None
        self.stdout = self.run()
        self.exit = Event()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.exit.set()

    def run(self):
        request = json.loads(self.stdin.getvalue())
        self.cfg.calls.append((request["url"], request["index"]))
        if self.cfg.playlist and request["index"] is None:
            yield b'{"status":"candidates","candidates":[{"index":1},{"index":2}]}'
            return
        yield b'{"status":"downloading","progress":0.5}'
        with wave.open(str(self.folder / "part0.wav"), "wb") as out:
            out.setparams((1, 2, 16000, 0, "NONE", ""))
            out.writeframes(self.cfg.sample * 3200)
        if self.cfg.block:
            self.cfg.started.set()
            assert self.exit.wait(timeout=5)
            return
        yield b'{"status":"fetched","parts":["part0.wav"],"title":"test"}'

    def wait(self, timeout):
        self.exit.set()
        return 0

    def terminate(self):
        self.exit.set()

    def poll(self):
        return 0 if self.exit.is_set() else None


def service(root):
    return SessionService(root, settings=Settings(gpu_batch=1), start_worker=False)


@pytest.fixture
def app(tmp_path, monkeypatch):
    cfg = SimpleNamespace(calls=[], sample=b"a", playlist=False, block=False, started=Event())
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: Worker(cfg, *a, **kw))
    rpc = Commands(service(tmp_path))
    rpc.cfg = cfg
    try:
        yield rpc
    finally:
        rpc.close()
        rpc.svc.close()


def get(app, aid):
    return app.call("asset", {"asset_id": aid}, True)


def download(app, **args):
    item = app.call("web", {"once": True, "consent": True, **args}, True)
    aid = item["asset_id"]
    if task := app.svc.web_tasks.get(aid):
        task.thread.join(timeout=5)
        assert not task.thread.is_alive()
    return get(app, aid)


def save_session(app, item, sid="s_1"):
    info = {
        "id": sid,
        "asset_id": item["asset_id"],
        "status": "cancelled",
        "created_ms": 1,
        "fingerprint": item["fingerprint"],
        "request": {"retention": {"signals": True, "media": False}},
    }
    app.svc.store.create(info)
    return info


def test_recover_saved_page_and_episode_after_restart(app, tmp_path):
    item = download(app, url=PAGE, index=2)
    aid = item["asset_id"]
    assert item["status"] == "ready" and item["web_source"] is True
    assert "web_source" not in asset_view(item)
    assert "do-not-log" not in json.dumps(item)
    assert b"do-not-log" not in app.svc.store.web_source(aid)
    save_session(app, item)
    save_session(app, item, "s_2")
    app.svc.close()
    assert not Path(item["path"]).exists()
    assert b"do-not-log" not in (tmp_path / "history.sqlite3").read_bytes()
    app.svc = service(tmp_path)
    assert get(app, aid)["status"] == "expired"
    restored = download(app, asset_id=aid)
    assert app.cfg.calls == [(PAGE, 2), (PAGE, 2)]
    assert restored["status"] == "ready" and restored["asset_id"] == aid
    assert fingerprint(Path(restored["path"])) == item["fingerprint"]
    assert len(app.svc.store.assets()) == 1
    app.svc.verify(restored)
    app.svc.delete("s_1")
    assert app.svc.store.web_source(aid)
    app.svc.delete("s_2")
    assert not app.svc.store.web_source(aid)


def test_changed_media_and_cancel_preserve_history_and_retry(app):
    item = download(app, url=PAGE)
    aid = item["asset_id"]
    info = save_session(app, item)
    app.svc.remove_cache(info)
    expired = app.svc.store.asset(aid)
    app.cfg.sample = b"b"
    bad = download(app, asset_id=aid)
    assert bad["error"]["code"] == "FILE_CHANGED"
    assert app.svc.store.asset(aid) == expired
    assert app.svc.cache_size() == 0
    app.cfg.block = True
    app.call("web", {"once": True, "consent": True, "asset_id": aid}, True)
    assert app.cfg.started.wait(5)
    task = app.svc.web_tasks[aid]
    assert get(app, aid)["progress"] == 0.5
    app.call("cancel_asset", {"asset_id": aid}, True)
    task.thread.join(timeout=5)
    assert get(app, aid)["error"]["code"] == "CANCELLED"
    assert app.svc.store.asset(aid) == expired and app.svc.cache_size() == 0
    app.cfg.block = False
    app.cfg.sample = b"a"
    assert download(app, asset_id=aid)["status"] == "ready"
    assert app.cfg.calls[-1] == (PAGE, None)
    assert app.svc.store.session("s_1")["fingerprint"] == item["fingerprint"]


def test_missing_cache_new_playlist_and_consent(app):
    item = download(app, url=PAGE)
    aid = item["asset_id"]
    Path(item["path"]).unlink()
    assert get(app, aid)["status"] == "expired" and not get(app, aid)["path"]
    with pytest.raises(ServiceError) as err:
        download(app, asset_id=aid, consent=False)
    assert err.value.error["code"] == "CONSENT_REQUIRED"
    with pytest.raises(ServiceError) as err:
        download(app, asset_id=aid, url="https://example.org/other")
    assert err.value.error["code"] == "RELINK_FORBIDDEN"
    app.cfg.playlist = True
    assert download(app, asset_id=aid)["status"] == "candidates"
    restored = download(app, asset_id=aid, index=2)
    assert restored["status"] == "ready" and restored["web_source"]
    Path(restored["path"]).unlink()
    assert download(app, asset_id=aid)["status"] == "ready"
    assert app.cfg.calls[-1] == (PAGE, 2)


def test_missing_or_unreadable_source_never_fetches(app):
    item = download(app, url=PAGE)
    aid = item["asset_id"]
    Path(item["path"]).unlink()
    app.svc.store.put_asset(item, web_source=b"corrupt")
    with pytest.raises(ServiceError) as err:
        download(app, asset_id=aid)
    assert err.value.error["code"] == "WEB_SOURCE_MISSING"
    app.svc.store.forget_asset(aid)
    item.pop("web_source")
    app.svc.store.put_asset(item)
    with pytest.raises(ServiceError) as err:
        download(app, asset_id=aid)
    assert err.value.error["code"] == "WEB_SOURCE_MISSING"
    assert app.cfg.calls == [(PAGE, None)]


def test_deleting_last_session_during_restore_does_not_recreate_media(app):
    item = download(app, url=PAGE)
    aid = item["asset_id"]
    info = save_session(app, item)
    app.svc.remove_cache(info)
    app.cfg.block = True
    app.call("web", {"once": True, "consent": True, "asset_id": aid}, True)
    assert app.cfg.started.wait(5)
    task = app.svc.web_tasks[aid]
    app.svc.delete(info["id"])
    task.thread.join(timeout=5)
    assert not app.svc.web_tasks and not app.svc.web_recoveries
    assert not app.svc.store.assets() and not app.svc.store.web_source(aid)
    assert app.svc.cache_size() == 0


def test_encryption_unavailable_never_falls_back_to_plaintext(app, monkeypatch):
    monkeypatch.setattr(web, "_seal_source", lambda *_: None)
    item = download(app, url=PAGE)
    assert item["status"] == "ready" and not item["web_source"]
    assert not app.svc.store.web_source(item["asset_id"])
    assert "do-not-log" not in json.dumps(app.svc.store.assets())


def test_split_stream_merge_reproducible(tmp_path):
    try:
        binary = ffmpeg()
    except ServiceError:
        pytest.skip("FFmpeg unavailable")
    svc = service(tmp_path)
    try:
        parts = [tmp_path / "part0.mp4", tmp_path / "part1.m4a"]
        for part, source, codec in zip(
            parts, ["color=s=64x64:d=0.2:r=25", "anullsrc=r=16000:cl=mono:d=0.2"], ["mpeg4", "aac"]
        ):
            subprocess.run(
                [binary, "-loglevel", "error", "-f", "lavfi", "-i", source, "-c", codec, str(part)],
                check=True,
            )
        fingerprints = []
        for aid in ("a_1", "a_2"):
            task = web.Fetch(svc, {"asset_id": aid}, {"url": PAGE, "index": 1})
            task.folder.mkdir(parents=True)
            fingerprints.append(fingerprint(task.merge(parts)))
        assert fingerprints[0] == fingerprints[1]
    finally:
        svc.close()
