import pytest
from fastapi.testclient import TestClient

from emotionscope.access import Tokens
from emotionscope.api import make_app
from emotionscope.service import SessionService
from emotionscope.contracts import Retention, Query
from emotionscope.export import write_export
from emotionscope.core.events import Draft


@pytest.fixture
def local(tmp_path):
    svc = SessionService(tmp_path, start_worker=False)
    sid = "s_1"
    topics = ["face.action", "speech.text", "audio.vad", "user.marker"]
    svc.store.create(
        dict(
            id=sid,
            name="secret.mp4",
            asset_id=None,
            status="completed",
            modules=topics,
            created_ms=1,
            request=dict(retention=Retention().model_dump()),
            progress_ms=800,
            duration_ms=1000,
            segment_id=0,
        )
    )
    svc.store.append(
        sid,
        [
            Draft("audio.vad", 0, dict(speech=True, p_speech=0.91), 500, "a1"),
            Draft("speech.text", 0, dict(text="PRIVATE", language="zh", final=True), 500, "a1"),
            Draft(
                "face.action",
                210,
                dict(kind="blink", peak_ms=280, strength=0.8, evidence=["eyeBlinkLeft"]),
                320,
                "f1",
            ),
            Draft("user.marker", 100, dict(label="=HYPERLINK(1)"), track=None),
        ],
        0,
        Retention(),
    )
    tokens = Tokens()
    key = tokens.issue(sessions=[sid], topics=topics, permissions=["read", "export"])
    client = TestClient(make_app(svc, tokens), base_url="http://127.0.0.1/api/v1/")
    client.headers["Authorization"] = "Bearer " + key
    yield client, svc, tokens
    svc.close()


def test_permissions(local):
    c, svc, tokens = local
    for path in (
        "capabilities",
        "sessions",
        "sessions/s_1",
        "sessions/s_1/events",
        "sessions/s_1/snapshot?at_ms=250",
        "sessions/s_1/export",
    ):
        response = c.get(path)
        assert response.status_code == 200, response.text
        assert "PRIVATE" not in response.text and "secret.mp4" not in response.text
    assert c.get("sessions/s_1/events?topics=speech.text").status_code == 403
    assert c.get("devices").status_code == 403
    assert c.get("sessions/other").status_code == 403
    assert c.delete("sessions/s_1").status_code == 403
    assert c.get("sessions", headers={"Origin": "https://example.com"}).status_code == 403
    assert c.get("sessions", headers={"Host": "test.example"}).status_code == 403
    assert c.get("sessions", headers={"Authorization": "Bearer invalid"}).status_code == 401
    tokens.revoke()
    assert c.get("capabilities").status_code == 401


def test_reconnect_and_csv(local, tmp_path):
    c, svc, tokens = local
    stream = c.get("sessions/s_1/stream?after_seq=0", headers={"Last-Event-ID": "1"})
    assert stream.status_code == 200 and "id: 3" in stream.text
    assert "PRIVATE" not in stream.text and "id: 1" not in stream.text
    assert c.get("sessions/s_1/stream?after_seq=500").status_code == 410
    assert c.get("sessions/s_1/export?format=csv").status_code == 400
    r = c.get("sessions/s_1/export?format=csv&topics=face.action")
    assert "data.peak_ms" in r.text and "blink" in r.text
    dest = tmp_path / "marks.csv"
    write_export(svc.store, "s_1", Query(topics=["user.marker"]), "csv", dest)
    assert "'=HYPERLINK" in dest.read_text("utf-8-sig")


@pytest.mark.parametrize("fmt", ["jsonl", "csv"])
def test_export_progress_counts_records_without_header(local, tmp_path, fmt):
    _, svc, _ = local
    svc.store.append(
        "s_1",
        [Draft("user.marker", i, {"label": str(i)}) for i in range(200, 460)],
        0,
        Retention(),
    )
    dest = tmp_path / ("markers." + fmt)
    updates = []
    write_export(svc.store, "s_1", Query(topics=["user.marker"]), fmt, dest, updates.append)
    assert [n for n in updates if n] == [128, 256]
    assert len(dest.read_text("utf-8-sig").splitlines()) == 261 + (fmt == "csv")


def test_invisible_auth(local, tmp_path):
    c, svc, tokens = local
    c.headers["Authorization"] = "Bearer " + tokens.issue(
        permissions=["read", "create"], sessions=[], roots=[]
    )
    assert c.post("assets", json={"kind": "file", "path": str(tmp_path / "img.png")}).status_code == 403
    assert (
        c.post(
            "sessions",
            json={
                "source": {"kind": "mic", "device_id": "d1"},
                "mode": "live",
                "channels": ["audio"],
                "modules": ["audio.vad"],
            },
        ).status_code
        == 403
    )
    assert c.get("sessions").json()["data"] == []


def test_stream_track_and_segment(local):
    c, svc, tokens = local
    response = c.get("sessions/s_1/stream?track_id=f1&segment_id=0")
    assert response.status_code == 200
    assert "blink" in response.text and "audio.vad" not in response.text
    assert not c.get("sessions/s_1/stream?segment_id=2").text
    assert c.get("sessions/s_1/stream", headers={"Last-Event-ID": "-1"}).status_code == 422
    assert c.get("sessions?token=").status_code == 400


def test_roles_without_any_readable_topic(local):
    c, _, tokens = local
    c.headers["Authorization"] = "Bearer " + tokens.issue(
        permissions=["read"], topics=["speech.text", "user.marker", "face.mesh"], sessions=["s_1"]
    )
    assert c.get("sessions/s_1/events").json()["data"] == []
    assert c.get("sessions/s_1/snapshot?at_ms=210").json()["data"] == []
    assert not c.get("sessions/s_1/stream").text
    assert c.get("sessions/s_1").json()["data"]["modules"] == []
    assert c.get("sessions/s_1/export").status_code == 403


def test_replay_durable_topics_after_restart(local):
    from emotionscope.storage.store import Store

    c, svc, tokens = local
    svc.store.close()
    svc.store = Store(svc.root)
    response = c.get("sessions/s_1/stream?topics=face.action")
    assert response.status_code == 200 and "blink" in response.text
    c.headers["Authorization"] = "Bearer " + tokens.issue(
        permissions=["read", "transcript"], topics=["speech.text"], sessions=["s_1"]
    )
    assert c.get("sessions/s_1/stream").status_code == 410


def test_public_wire_schema(local):
    from emotionscope import responses as wire

    client, svc, tokens = local
    for path, schema in [
        ("capabilities", wire.Capabilities),
        ("sessions", wire.Sessions),
        ("sessions/s_1", wire.Session),
        ("sessions/s_1/events", wire.Events),
        ("sessions/s_1/snapshot?at_ms=250", wire.Snapshot),
    ]:
        response = client.get(path)
        assert response.status_code == 200
        schema.model_validate(response.json())
    wire.ErrorBody.model_validate(client.get("sessions/other").json())
    spec = client.app.openapi()
    ops = spec["paths"]
    assert (
        "text/event-stream"
        in ops["/api/v1/sessions/{sid}/stream"]["get"]["responses"]["200"]["content"]
    )
    assert (
        "Session"
        in ops["/api/v1/sessions"]["post"]["responses"]["202"]["content"]["application/json"]["schema"][
            "$ref"
        ]
    )
