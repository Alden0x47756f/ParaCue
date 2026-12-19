"""Crash cleanup, no-history and settings recovery on isolated test folders."""

import wave
import pytest

from emotionscope import settings
from emotionscope.service import SessionService
from emotionscope.contracts import SessionRequest, Control
from emotionscope.settings import Settings
from emotionscope.storage.store import safeid


def make_audio(path):
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", ""))
        out.writeframes(bytes(32000))
    return path


@pytest.mark.parametrize("interrupted", [False, True])
def test_discard_without_history(tmp_path, interrupted):
    svc = SessionService(tmp_path, start_worker=False, settings=Settings(history=False))
    path = make_audio(tmp_path / "不进历史.wav")
    asset = svc.import_file(path)
    svc.import_file(make_audio(tmp_path / "未提交.wav"))
    req = SessionRequest(
        source={"kind": "asset", "asset_id": asset["asset_id"]},
        channels=["audio"],
        modules=["audio.vad"],
        mode="batch",
        retention={"signals": False},
    )
    item = svc.create(req)
    if interrupted:
        # Model an unclean shutdown, bypassing close hooks.
        svc.store.db.close()
    else:
        svc.control(item["id"], Control(action="cancel"))
        svc.close()
    svc = SessionService(tmp_path, start_worker=False)
    try:
        assert svc.store.list_sessions() == [] and svc.store.assets() == []
        assert path.exists()
    finally:
        svc.close()
    assert path.name.encode() not in (tmp_path / "history.sqlite3").read_bytes()


def test_orphaned_capture_and_web_cache(tmp_path):
    folder = tmp_path / "cache"
    web = folder / safeid("a")
    web.mkdir(parents=True)
    parts = [
        folder / (safeid("capture") + ".mp4"),
        folder / (safeid("preview") + ".m4a"),
        web / "part0.mp4",
        web / "tracks.mkv",
    ]
    untouched = [web / "user.txt", folder / "preview_named.mp4", tmp_path / "original.mp4"]
    for p in parts + untouched:
        p.write_bytes(b"file")
    svc = SessionService(tmp_path, start_worker=False)
    try:
        assert not any(p.exists() for p in parts)
        assert all(p.exists() for p in untouched)
        svc.discard_path(untouched[-1])
        assert untouched[-1].is_file()
    finally:
        svc.close()


def test_broken_config_preserved_until_explicit_save(tmp_path, monkeypatch):
    config = tmp_path / "settings.json"
    monkeypatch.setattr(settings, "CONFIG", config)
    bad = b'{"history":oops'
    config.write_bytes(bad)
    svc = SessionService(tmp_path, start_worker=False)
    try:
        assert svc.startup_notice
        assert not svc.settings.history
        assert svc.settings.network == "local_only"
        assert config.read_bytes() == bad
        svc.configure({"history": True})
        assert Settings.read().history and not svc.startup_notice
        assert next(tmp_path.glob("settings.backup-*.json")).read_bytes() == bad
    finally:
        svc.close()
