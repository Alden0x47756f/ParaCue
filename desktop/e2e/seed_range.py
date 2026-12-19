"""Prepare the isolated WebView fixture, using the local two-track test video."""

from pathlib import Path
from time import time_ns

from emotionscope.contracts import SessionRequest
from emotionscope.core.events import Draft
from emotionscope.service import SessionService, Settings

root = Path(__file__).resolve().parents[2]
qa = root / ".dev/workbench-1217/qa"
if (qa / "data").resolve() != qa / "data" or not (qa / "EmotionScope.exe").is_file():
    raise SystemExit("Set up the isolated QA root first.")
svc = SessionService(
    (qa / "data").resolve(), settings=Settings(backend="cpu"), start_worker=False
)
db = svc.store
sid = "s_workbench1217"
try:
    if any(row["id"] == sid for row in db.list_sessions()):
        raise SystemExit(0)
    file = (root / ".dev/samples/two-tracks.mp4").resolve()
    a = svc.import_file(str(file))
    req = SessionRequest(
        source={"kind": "asset", "asset_id": a["asset_id"]},
        mode="batch",
        backend="cpu",
        channels=["visual", "audio"],
        modules=[
            "face.box",
            "face.expression",
            "face.au",
            "body.action",
            "speech.text",
            "audio.vad",
            "audio.prosody",
        ],
        retention={"signals": True, "transcript": True},
    )
    duration = a["duration_ms"]
    assert duration >= 1900
    events = []
    for ms in range(0, duration, 50):
        value = ms / duration
        events += [
            Draft(
                "face.box",
                ms,
                {"xywh": [0.2, 0.2, 0.3, 0.4], "det_score": 0.9},
                track="f1",
            ),
            Draft(
                "face.expression",
                ms,
                {
                    "scores": {"neutral": 1 - value, "happy": value},
                    "top": "neutral" if value < 0.5 else "happy",
                },
                track="f1",
            ),
            Draft(
                "face.au",
                ms,
                {"values": {"AU12": value, "AU01": 1 - value}, "scale": "probability"},
                track="f1",
            ),
            Draft(
                "audio.prosody",
                ms,
                {"f0_hz": 120 + value * 60, "rms_dbfs": -25, "pause_ms": 0},
                ms + 50,
            ),
            Draft("audio.vad", ms, {"speech": True, "p_speech": 0.96}, ms + 50),
        ]
    events += [
        Draft(
            "speech.text",
            340,
            {
                "text": "Did you leave at six?",
                "language": "en",
                "final": True,
                "speaker_id": "s1",
            },
            end=710,
            track="a1",
        ),
        Draft(
            "speech.text",
            880,
            {
                "text": "I left at seven.",
                "language": "en",
                "final": True,
                "speaker_id": "s2",
            },
            end=1610,
            track="a1",
        ),
        Draft(
            "body.action",
            450,
            {"kind": "hand_at_chin", "samples": 3},
            end=951,
            track="f1",
        ),
        Draft(
            "body.action",
            450,
            {"kind": "hand_at_chin", "samples": 5},
            end=1451,
            track="f1",
            rev=3,
        ),
    ]
    db.create(
        {
            "id": sid,
            "created_ms": time_ns() // 1000000,
            "name": a["name"],
            "kind": "video",
            "asset_id": a["asset_id"],
            "fingerprint": a["fingerprint"],
            "duration_ms": duration,
            "progress_ms": duration,
            "segment_id": 0,
            "modules": req.modules,
            "request": req.model_dump(),
            "config_version": 1,
            "status": "completed",
            "backend": {},
            "dropped": 0,
            "error": None,
            "model_run": {
                "state": "completed",
                "interval": 5,
                "model": "local",
                "total": 1,
                "done": 1,
                "skipped": 1,
                "failed": 0,
            },
        }
    )
    db.append(sid, events, 0, req.retention)
    print(sid, len(events), duration)
finally:
    svc.close()
