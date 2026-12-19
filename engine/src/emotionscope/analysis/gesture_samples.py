"""Collect trustworthy sparse face measurements in media time for local gestures."""

from __future__ import annotations

from collections import defaultdict

from .personal import BREAKS

_LOOK = tuple("eyeLook" + d + side for d in ("In", "Out", "Up", "Down") for side in ("Left", "Right"))


def collect(rows, samples):
    """Pass rows through once; keep no images, meshes or embedding vectors."""
    for r in rows:
        topic = r["topic"]
        face = r.get("track_id")
        t = r["start_ms"]
        if topic == "system.quality" or r["status"] != "ok":
            if r.get("reason") in BREAKS:
                samples[face].append((t, face, None, {}))
        elif face and (r.get("quality") is None or r["quality"] >= 0.45):
            raw = r.get("source_track_id") or face
            if topic == "face.au":
                values = r["data"]["values"]
                data = {k: values[k.upper()] for k in ("au01", "au02") if k.upper() in values}
                if "AU04" in values and r["data"].get("scale", "probability") == "probability":
                    data["au04"] = values["AU04"]
                if data:
                    samples[face].append((t, face, raw, data))
            elif topic == "face.shape":
                w = r["data"]["weights"]
                if "browDownLeft" in w and "browDownRight" in w:
                    data = {"down": (w["browDownLeft"] + w["browDownRight"]) / 2}
                    # Retain just the strongest gaze excursion for a veto,
                    # never as a separate emotion measurement.
                    data["look"] = max(w.get(key, 0) for key in _LOOK)
                    samples[face].append((t, face, raw, data))
            elif topic == "face.pose":
                source = r.get("source")
                if source in ("pyfeat-2.8", "mediapipe-1"):
                    # MediaPipe's y axis points up. Py-Feat pitch increases
                    # when lowering the head. Keep journal angles untouched.
                    sign = -1 if source == "mediapipe-1" else 1
                    data = {"pitch": sign * r["data"]["pitch_deg"], "yaw": r["data"]["yaw_deg"]}
                    samples[face].append((t, face, raw, data))
        yield r


def derived(samples, start, end, actions):
    from .brief_gestures import detect

    shared = samples.get(None, [])
    known = defaultdict(list)
    for r in actions:
        if r["topic"] == "face.action":
            known[r["track_id"]].append(r)
    for face, points in samples.items():
        if not face or not points:
            continue
        combined = sorted(points + shared, key=lambda x: (x[0], x[2] is not None))
        for mark in detect(combined, face, start, end, known[face]):
            yield {
                "topic": "derived.gesture",
                "track_id": face,
                "status": "ok",
                "data": mark,
                "start_ms": mark["start_ms"],
                "end_ms": mark["end_ms"],
            }
