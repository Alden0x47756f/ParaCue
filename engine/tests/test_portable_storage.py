import shutil
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from emotionscope.contracts import Retention, Query, SessionRequest, ServiceError
from emotionscope.core.events import Draft
from emotionscope.core.jobs import Runner, Job
from emotionscope.storage.chunks import MESH_MAGIC, encode_event, unpack
from emotionscope.storage.store import Store


@pytest.mark.parametrize("retain", [True, False])
def test_compact_mesh_roundtrip(tmp_path, retain):
    root = tmp_path / "history"
    db = Store(root)
    policy = Retention(mesh=retain)
    db.create({"id": "s", "request": {"retention": policy.model_dump()}, "created_ms": 42})
    data = dict(
        points=[[round(i / 478, 5), 0.125, round(-i / 1000, 5)] for i in range(478)],
        layout="mediapipe-478",
    )
    row = Draft("face.mesh", 45, data, track="f1", source="unit")
    [event] = db.append("s", [row], 0, policy)
    assert encode_event(event).startswith(MESH_MAGIC)
    assert db.events("s", Query())["data"][0]["data"] == data
    with pytest.raises(ServiceError):
        unpack(encode_event(event)[:-1])
    data["points"][4][1] = 0.1234567
    event = row.event("s", 0, 2)
    assert not encode_event(event).startswith(MESH_MAGIC)
    assert unpack(encode_event(event))["data"] == data
    data["points"][4][2] = float("nan")
    with pytest.raises(ValidationError):
        row.event("s", 0, 2)
    db.close()
    reader = Store(root)
    stored = reader.events("s", Query())["data"]
    assert len(stored) == int(retain)
    if retain:
        assert stored[0]["data"]["points"][4][1] == 0.125
    reader.close()


def test_move_keeps_cache_but_not_external_media(tmp_path):
    old = tmp_path / "old" / "data"
    db = Store(old)
    cached = old / "cache" / "a_105" / "part0.mp4"
    cached.parent.mkdir(parents=True)
    cached.write_bytes(b"demo")
    other = tmp_path / "original.mp4"
    db.put_asset(dict(asset_id="a", cache=True, path=str(cached)))
    db.put_asset(dict(asset_id="b", cache=False, path=str(other)))
    db.close()
    new = tmp_path / "新 目录" / "data"
    shutil.copytree(old, new)
    moved = Store(new)
    assert moved.asset("a")["path"] == str(new / "cache" / "a_105" / "part0.mp4")
    assert moved.asset("b")["path"] == str(other)
    assert moved.asset("a") in moved.assets()
    with pytest.raises(ServiceError):
        moved._asset_record('{"path":"$cache/../external.mov"}')
    moved.close()


def test_writer_stops_after_failure():
    count = []

    def append(*args):
        count.append(1)
        raise OSError("synthetic write failure")

    svc = SimpleNamespace(store=SimpleNamespace(append=append), pool=None)
    req = SessionRequest(
        source={"kind": "asset", "asset_id": "id"},
        mode="batch",
        channels=["audio"],
        modules=["audio.vad"],
    )
    runner = Runner(svc, Job("s", req))
    with ThreadPoolExecutor(max_workers=1) as writer:
        first = writer.submit(runner._write, [], 0, {}, False)
        second = writer.submit(runner._write, [], 0, {}, False)
        for pending in (first, second):
            with pytest.raises(OSError):
                pending.result()
    assert count == [1]
