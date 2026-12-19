"""Sequential CLI submission and the desktop-only playback boundary. Local fixtures only."""

import json
import os
import wave

import pytest
from PIL import Image

from emotionscope import bridge, cli, settings
from emotionscope.commands import Commands
from emotionscope.contracts import ServiceError
from emotionscope.service import SessionService


def make_wave(path):
    path.parent.mkdir(exist_ok=True, parents=True)
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", ""))
        out.writeframes(bytes(16000))
    return path


@pytest.fixture
def engine(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "CONFIG", tmp_path / "config.json")
    svc = SessionService(tmp_path / "data", settings.Settings(backend="cpu"), start_worker=False)
    commands = Commands(svc)
    try:
        yield commands
    finally:
        commands.close()
        svc.close()


def grant(engine, root, **more):
    config = {"permissions": ["read", "create"], "topics": ["audio.prosody"], "import_root": str(root)}
    engine.call("configure", {"changes": {"cli": {**config, **more}}}, True)


def args(path):
    return {
        "path": str(path),
        "request": {
            "source": {"kind": "asset", "asset_id": "a_pending"},
            "mode": "batch",
            "modules": ["audio.prosody"],
            "channels": ["audio"],
        },
    }


def forbidden(engine, payload, method="batch_item"):
    with pytest.raises(ServiceError) as error:
        engine.call(method, payload, False)
    assert error.value.status == 403


def test_batch_requires_grant_for_every_file_and_existing_cli_ids(engine, tmp_path):
    root = tmp_path / "recordings"
    inside = make_wave(root / "子目录" / "声音.wav")
    outside = make_wave(tmp_path / "recordings-2" / "other.wav")
    forbidden(engine, args(inside))
    grant(engine, root, permissions=["create"])
    forbidden(engine, args(inside))
    grant(engine, root, topics=[])
    forbidden(engine, args(inside))
    grant(engine, root)
    forbidden(engine, args(root / ".." / "recordings-2" / outside.name))
    forbidden(engine, args(outside))
    assert not engine.svc.jobs
    item = engine.call("batch_item", args(inside), False)
    assert "path" not in item and "name" not in item
    req = engine.svc.store.session(item["id"])["request"]
    assert req["mode"] == "batch" and not req["follow_player"]
    grant(engine, outside.parent)
    forbidden(engine, args(inside))
    for method in ("create", "batch_item"):
        forbidden(engine, {"request": req}, method)
    engine.call("batch_item", args(outside), False)
    grant(engine, root, permissions=["read"])
    assert not engine.svc.settings.cli.import_root
    forbidden(engine, args(inside))


def test_cli_directory_link_must_not_escape(engine, tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    outside = make_wave(tmp_path / "private" / "voice.wav")
    alias = root / "link"
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(outside.parent), str(alias))
    else:
        alias.symlink_to(outside.parent, target_is_directory=True)
    grant(engine, root)
    forbidden(engine, args(alias / outside.name))
    assert not engine.svc.jobs


def test_desktop_requires_live_clock_and_retains_stills(engine, tmp_path):
    audio = make_wave(tmp_path / "fixture.wav")
    req = args(audio)["request"]
    req["source"]["asset_id"] = engine.svc.import_file(audio)["asset_id"]
    for mode, follow in [("batch", False), ("batch", True), ("live", False)]:
        with pytest.raises(ServiceError) as exc:
            engine.call("create", {"request": dict(req, mode=mode, follow_player=follow)}, True)
        assert exc.value.error["code"] == "REALTIME_REQUIRED"
    still = tmp_path / "image.png"
    Image.new("RGB", (32, 32)).save(still)
    photo = args(still)["request"]
    photo.update(channels=["visual"], modules=["face.box"])
    photo["source"]["asset_id"] = engine.svc.import_file(still)["asset_id"]
    item = engine.call("create", {"request": photo}, True)
    assert item["kind"] == "image" and not item["request"]["follow_player"]
    engine.call("control", {"id": item["id"], "command": {"action": "cancel"}}, True)
    item = engine.call("create", {"request": dict(req, mode="live", follow_player=True)}, True)
    assert item["kind"] == "audio" and item["request"]["follow_player"]
    with pytest.raises(ServiceError) as exc:
        engine.call("create", {"request": dict(req, mode="live", follow_player=True)}, True)
    assert exc.value.error["code"] == "BUSY"


def test_cli_waits_and_stops_on_revoked_permissions(monkeypatch, capsys):
    monkeypatch.setattr(bridge, "ensure", dict)
    monkeypatch.setattr(cli.time, "sleep", lambda *_: None)
    calls = []

    def request(method, params, **kwargs):
        calls.append(method)
        if method == "batch_item":
            item = params["request"]
            assert item["mode"] == "batch"
            if item["source"]["asset_id"] == "b":
                raise ServiceError("FORBIDDEN", "已撤销", 403)
            return {"id": "s1", "status": "queued"}
        assert method == "status" and params["id"] == "s1"
        return {"status": "running" if len(calls) == 2 else "completed"}

    monkeypatch.setattr(bridge, "request", request)
    result = cli.main(
        [
            "batch",
            "--asset",
            "a",
            "b",
            "c",
            "--channels",
            "audio",
            "--modules",
            "audio.prosody",
            "--json",
        ]
    )
    assert result == 3
    response = json.loads(capsys.readouterr().out)
    assert response["remaining"] == 1
    assert [r["status"] for r in response["data"]] == ["completed", "failed"]
    assert calls == ["batch_item", "status", "status", "batch_item"]
