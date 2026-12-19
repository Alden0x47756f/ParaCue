"""Playback, cache lifetime and session names, all in disposable local folders."""

import shutil
import time
import wave

import pytest
from pydantic import ValidationError

from emotionscope.commands import Commands
from emotionscope.contracts import ServiceError, SessionRequest
from emotionscope.service import SessionService
from emotionscope.settings import Settings
from emotionscope.storage.store import safeid


def cached_wav(svc):
    aid = safeid("a")
    path = svc.root / "cache" / aid / "part0.wav"
    path.parent.mkdir(parents=True)
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", ""))
        out.writeframes(bytes(32000))
    svc.import_file(path, kind="web", cache=True, asset_id=aid)
    return aid, path


def analyze(svc, aid, keep):
    item = svc.create(
        SessionRequest(
            source={"kind": "asset", "asset_id": aid},
            channels=["audio"],
            modules=["audio.prosody"],
            mode="batch",
            retention={"signals": True, "allow_spool": True, "media": keep},
        )
    )
    deadline = time.monotonic() + 20
    while item["status"] in {"queued", "preparing", "running"} and time.monotonic() < deadline:
        time.sleep(0.03)
        item = svc.store.session(item["id"])
    assert item["status"] == "completed", item.get("error")
    return item["id"]


@pytest.mark.parametrize("keep", [False, True])
def test_web_replay_after_finish_and_restart(tmp_path, keep):
    svc = SessionService(tmp_path, settings=Settings())
    try:
        aid, source = cached_wav(svc)
        original = tmp_path / "副本.wav"
        shutil.copyfile(source, original)
        sid = analyze(svc, aid, keep)
        svc.verify(svc.store.asset(aid))
        assert source.exists()
    finally:
        svc.close()
    assert source.exists() == keep
    svc = SessionService(tmp_path, settings=Settings(), start_worker=False)
    try:
        asset = svc.store.asset(aid)
        if not keep:
            assert asset["status"] == "expired" and not asset["path"]
            with pytest.raises(ServiceError):
                svc.relink(aid, tmp_path / "不存在.wav")
            asset = svc.relink(aid, original)
            assert asset["origin"] == "file" and not asset["cache"]
        svc.verify(asset)
        svc.delete(sid)
        assert original.exists() and not source.exists()
    finally:
        svc.close()


def test_other_session_removal_does_not_interrupt_temporary_replay(tmp_path):
    svc = SessionService(tmp_path, settings=Settings())
    try:
        aid, source = cached_wav(svc)
        saved = analyze(svc, aid, True)
        analyze(svc, aid, False)
        svc.delete(saved)
        svc.verify(svc.store.asset(aid))
    finally:
        svc.close()
    assert not source.exists()


def test_shared_asset_and_private_session_names(tmp_path):
    svc = SessionService(tmp_path, settings=Settings())
    try:
        aid, source = cached_wav(svc)
        a = analyze(svc, aid, True)
        b = analyze(svc, aid, True)
        api = Commands(svc)
        args = {"id": b, "speaker": {"speaker_id": "s1", "name": "  主持人  "}}
        with pytest.raises(ServiceError):
            api.call("rename_speaker", args, False)
        assert api.call("rename_speaker", args, True) == {"s1": "主持人"}
        assert "speaker_names" not in api.call("status", {"id": b}, False)
        assert not svc.store.session(a).get("speaker_names")
        for sid, name in (("a1", "坏编号"), ("s1", "\n"), ("s1", "a" * 33)):
            with pytest.raises(ValidationError):
                api.call(
                    "rename_speaker", {"id": b, "speaker": {"speaker_id": sid, "name": name}}, True
                )
        svc.delete(a)
        assert source.exists()
    finally:
        svc.close()
    svc = SessionService(tmp_path, settings=Settings(), start_worker=False)
    try:
        assert svc.store.session(b)["speaker_names"] == {"s1": "主持人"}
        args["speaker"]["name"] = ""
        assert Commands(svc).call("rename_speaker", args, True) == {}
        svc.delete(b)
        assert not source.exists()
    finally:
        svc.close()
