"""A saved session owns only clearly scoped files in its data directory."""

import shutil
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest
from emotionscope.contracts import Retention, ServiceError
from emotionscope.service import SessionService
from emotionscope.settings import Settings
from emotionscope.sources import preview
from emotionscope.sources.file import fingerprint
from emotionscope.storage.archive import preserve
from emotionscope.storage.store import Store

AID = "a_00112233445566778899"
JOB = SimpleNamespace(gate=lambda: None)


def save(svc, sid, *, aid=AID):
    svc.store.create(
        {
            "id": sid,
            "status": "cancelled",
            "asset_id": aid,
            "created_ms": 0,
            "request": {"retention": Retention(signals=True, media=False).model_dump()},
        }
    )


@pytest.mark.parametrize("origin", ["web", "recording"])
def test_temporary_shared_media_survives_until_last_session_is_deleted(tmp_path, origin):
    svc = SessionService(tmp_path, settings=Settings(), start_worker=False)
    try:
        cache = tmp_path / "cache"
        media = (
            cache / AID / "part0.mp4" if origin == "web" else cache / "capture_0123456789abcdef0123.mp4"
        )
        media.parent.mkdir(parents=True, exist_ok=True)
        media.write_bytes(b"cached")
        proxy = cache / "preview_0123456789abcdef0123.mp4"
        proxy.write_bytes(b"preview")
        svc.store.put_asset(
            dict(asset_id=AID, origin=origin, path=str(media), cache=True, preview=str(proxy))
        )
        save(svc, "one")
        save(svc, "two")
        svc.delete("one")
        assert media.exists() and proxy.exists()
        svc.delete("two")
        assert not media.exists() and not proxy.exists() and not svc.store.assets()
        assert not (cache / AID).exists()
    finally:
        svc.close()


def test_last_delete_waits_for_preview_and_prevents_late_asset_write(tmp_path, monkeypatch):
    svc = SessionService(tmp_path, settings=Settings(), start_worker=False)
    started, terminated = Event(), Event()

    class Process:
        def __init__(self, args, **kwargs):
            Path(args[-1]).write_bytes(b"unfinished preview")
            started.set()

        def poll(self):
            return -1 if terminated.is_set() else None

        def terminate(self):
            terminated.set()

        def wait(self, timeout):
            assert terminated.wait(timeout)
            return -1

    monkeypatch.setattr(preview.subprocess, "Popen", Process)
    monkeypatch.setattr(preview, "ffmpeg", lambda: "ffmpeg")
    original = tmp_path / "source.mp4"
    original.write_bytes(b"original")
    try:
        obj = seed(svc.store, original)
        svc.store.put_asset(dict(obj, kind="video", status="ready", channels=["visual"]))
        save(svc, "one")
        save(svc, "two")
        preview.convert(svc, AID, True)
        assert started.wait(3)
        svc.delete("one")
        assert not terminated.is_set()
        svc.delete("two")
        assert terminated.is_set() and not svc.transcodes
        assert not svc.store.assets() and not list((tmp_path / "cache").iterdir())
        assert original.read_bytes() == b"original"
    finally:
        terminated.set()
        svc.close()


def test_last_delete_reclaims_sqlite_space_and_can_start_new_session(tmp_path):
    svc = SessionService(tmp_path, settings=Settings(), start_worker=False)
    try:
        save(svc, "one", aid=None)
        save(svc, "two", aid=None)
        db = svc.store.db
        with db:
            db.execute("INSERT INTO reports VALUES ('one','behavior',0,zeroblob(4194304))")
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        history = tmp_path / "history.sqlite3"
        assert history.stat().st_size > 4 * 1024**2
        svc.delete("one")
        assert history.stat().st_size > 4 * 1024**2
        assert svc.store.session("two")["id"] == "two"
        svc.delete("two")
        assert history.stat().st_size < 1024**2
        assert not (tmp_path / "history.sqlite3-wal").stat().st_size
        save(svc, "three", aid=None)
        assert svc.store.session("three")["id"] == "three"
    finally:
        svc.close()


def test_cleanup_only_removes_interrupted_archive_copy(tmp_path):
    library = tmp_path / "library"
    library.mkdir()
    partial = library / "copy_0123456789abcdef0123.tmp"
    untouched = [library / "copy_original.tmp", library / "original.mp4", tmp_path / partial.name]
    for path in [partial, *untouched]:
        path.write_bytes(b"file")
    svc = SessionService(tmp_path, settings=Settings(), start_worker=False)
    try:
        assert not partial.exists()
        assert all(path.exists() for path in untouched)
    finally:
        svc.close()


def test_locked_copy_can_be_deleted_on_retry_without_losing_the_session(tmp_path, monkeypatch):
    svc = SessionService(tmp_path, settings=Settings(), start_worker=False)
    try:
        original = tmp_path / "original.mp4"
        original.write_bytes(b"source")
        copy = Path(preserve(svc.store, JOB, seed(svc.store, original))["path"])
        save(svc, "one")
        with monkeypatch.context() as patch:

            def locked(*args, **kwargs):
                raise PermissionError()

            patch.setattr(Path, "unlink", locked)
            with pytest.raises(ServiceError) as err:
                svc.delete("one")
            assert err.value.error["code"] == "MEDIA_BUSY"
        assert svc.store.session("one")["id"] == "one" and copy.exists()
        svc.delete("one")
        assert not copy.exists() and original.read_bytes() == b"source"
    finally:
        svc.close()


def seed(db, original):
    obj = {"asset_id": AID, "cache": False, "path": str(original), "fingerprint": fingerprint(original)}
    db.put_asset(obj)
    return obj


def test_two_records_share_copy_and_preview_across_move(tmp_path):
    source = tmp_path / "原片.mp4"
    source.write_bytes(b"original")
    old = tmp_path / "old"
    db = Store(old)
    obj = seed(db, source)
    preview = old / "cache" / "preview_00112233445566778899.mp4"
    preview.parent.mkdir(exist_ok=True)
    preview.write_bytes(b"preview")
    db.put_asset(dict(obj, preview=str(preview), preview_status="ready"))
    obj = preserve(db, JOB, obj)
    assert obj == preserve(db, JOB, obj)
    assert Path(obj["path"]).read_bytes() == source.read_bytes()
    for i in ("one", "two"):
        db.create(
            {
                "id": i,
                "status": "completed",
                "asset_id": AID,
                "created_ms": 0,
                "request": {"retention": Retention(media=True, transcript=True).model_dump()},
            }
        )
        db.save_report(i, "review", {"summary": i})
    db.close()
    new = tmp_path / "新目录"
    shutil.copytree(old, new)
    svc = SessionService(new, start_worker=False)
    try:
        obj = svc.store.asset(AID)
        copy = Path(obj["path"])
        replay = Path(obj["preview"])
        assert copy == new / "library" / (AID + ".mp4") and copy.read_bytes() == source.read_bytes()
        assert replay == new / "cache" / preview.name and replay.exists()
        svc.delete("one")
        assert copy.exists() and replay.exists()
        assert svc.store.reports("two")[0]["body"] == {"summary": "two"}
        svc.delete("two")
        assert not copy.exists() and not replay.exists()
        assert source.read_bytes() == b"original" and preview.exists()
    finally:
        svc.close()


def test_copy_rejects_inconsistent_source_and_unsafe_location(tmp_path):
    source = tmp_path / "source.mkv"
    source.write_bytes(b"initial")
    db = Store(tmp_path / "data")
    try:
        obj = seed(db, source)
        source.write_bytes(b"changed")
        with pytest.raises(ServiceError) as exc:
            preserve(db, JOB, obj)
        assert exc.value.error["code"] == "FILE_CHANGED"
        assert not list((db.root / "library").iterdir())
        assert db.asset(AID)["path"] == str(source)
        with pytest.raises(ServiceError):
            preserve(db, JOB, dict(obj, asset_id="../escape"))
        with pytest.raises(ServiceError):
            db._asset_record('{"archived":true,"asset_id":"source","path":"$library/../../source.mkv"}')
        assert source.exists()
    finally:
        db.close()
