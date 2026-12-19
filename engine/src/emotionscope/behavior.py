"""Local, non-verbal observations only. No text, identity inference or calibrated lie score."""

from collections import Counter, defaultdict
from statistics import median

from .contracts import Query, ServiceError
from .research import summarize

TOPICS = [
    "face.box",
    "face.action",
    "body.action",
    "face.au",
    "face.expression",
    "face.pose",
    "audio.prosody",
    "audio.expression",
    "system.quality",
]


def analyze(store, args):
    sid, seg, start, end = (args.get(k) for k in ("id", "segment", "from_ms", "to_ms"))
    info = store.session(sid)
    span = info["request"]["range"]
    low = span["from_ms"]
    high = (
        min(span["to_ms"] or info["progress_ms"], info["progress_ms"])
        if not info["segment_id"]
        else info["duration_ms"]
    )
    if info.get("played_segments") and type(seg) is int:
        low, high = info["played_segments"].get(str(seg), (0, 0))
    if (
        not all(type(i) is int for i in (seg, start, end))
        or not 0 <= seg <= info["segment_id"]
        or not low <= start < end <= high
        or end - start > 600000
    ):
        raise ServiceError("RANGE", "请选择已解析的时间范围，最长 10 分钟。")
    # Keep the baseline nearby. Never pool different segments or different faces.
    left, right = max(low, start - 5000), min(high, end + 5000)
    q = Query(segment_id=seg, topics=TOPICS, from_ms=left, to_ms=right, limit=1000)
    rows = list(store.iterate(sid, q, workbench=True))
    visible = Counter(
        r["track_id"]
        for r in rows
        if r["topic"] == "face.box"
        and r["status"] == "ok"
        and r["track_id"]
        and start <= r["start_ms"] < end
    )
    face = args.get("face") or (next(iter(visible)) if len(visible) == 1 else None)
    if isinstance(face, str):
        face = info.get("face_aliases", {}).get(face, face)
    if not visible:
        raise ServiceError("NO_FACE", "选区没有可跟踪的人脸，请选择人物出镜的时间。")
    if not isinstance(face, str) or face not in visible:
        raise ServiceError(
            "FACE",
            "这段画面有多个或不同的人脸编号，请选择观察对象。",
            details=[{"faces": list(visible)}],
        )
    windows = [summarize(rows, a, b, face) for a, b in [(left, start), (start, end), (end, right)]]
    marks, units, pitch, voice, speakers = [], defaultdict(list), [], Counter(), set()
    angles = []
    for r in rows:
        t, u, d = r["start_ms"], r["end_ms"], r["data"]
        if r["topic"] == "body.action" and r["status"] == "ok" and r["track_id"] == face:
            if t < end and u > start:
                marks.append(
                    {
                        "at_ms": max(start, t),
                        "kind": d["kind"],
                        "duration_ms": min(u, end) - max(t, start),
                    }
                )
            continue
        if not (start <= t < end and u <= end and r["status"] == "ok"):
            if (
                r["topic"] == "audio.expression"
                and r["status"] == "ok"
                and t < end
                and u > start
                and d.get("speaker_id")
            ):
                speakers.add(d["speaker_id"])
            continue
        if r["topic"].startswith("face.") and r["track_id"] != face:
            continue
        if r["topic"] == "face.action":
            marks.append(
                {
                    "at_ms": d["peak_ms"],
                    "kind": d["kind"],
                    "duration_ms": u - t,
                    "strength": d["strength"],
                }
            )
        elif r["topic"] == "face.pose":
            angles.append((t, d["yaw_deg"], d["pitch_deg"]))
        elif r["topic"] == "face.au" and d.get("scale") == "probability":
            for k, v in d["values"].items():
                units[k].append((v, t))
        elif r["topic"] == "audio.prosody" and d.get("f0_hz"):
            pitch.append((d["f0_hz"], t))
        elif r["topic"] == "audio.expression":
            if d.get("speaker_id"):
                speakers.add(d["speaker_id"])
            if d.get("label") not in (None, "unknown", "emo_unknown"):
                voice[d["label"]] += 1
    peaks = []
    for k, samples in units.items():
        if len(samples) < 3:
            continue
        value, at = max(samples)
        baseline = median(x for x, _ in samples)
        if value > baseline:
            peaks.append({"unit": k, "at_ms": at, "peak": value, "median": baseline})
    peaks.sort(key=lambda x: x["peak"] - x["median"], reverse=True)
    # A short overlap with a sustained posture is not a new brief facial action.
    matches = [m for m in marks if "strength" in m and 0 < m["duration_ms"] <= 500]
    linked = (
        args.get("linked") is True
        and len(speakers) <= 1
        and "audio" in info["request"].get("channels", [])
    )
    pose = []
    if len(angles) >= 3:
        for i, label in ((1, "左右转头"), (2, "俯仰")):
            typical = median(row[i] for row in angles)
            distance, at = max((abs((row[i] - typical + 180) % 360 - 180), row[0]) for row in angles)
            if round(distance) > 0:
                pose.append({"name": label, "at_ms": at, "degrees": round(distance)})
    notes = []
    if "audio" not in info["request"].get("channels", []):
        notes.append("未分析音轨，仅显示所选人脸的动作。")
    elif not linked:
        notes.append(
            "声音来自整条音轨，不能归给这张脸。"
            if len(speakers) <= 1
            else "有多个发言人编号，请缩短选区再核对声画归属。"
        )
    if windows[1].get("flags") or (windows[1].get("quality", 1) < 0.45):
        notes.append("跟踪或画质存在不确定性，动作变化可能来自遮挡或切镜。")
    if matches:
        notes.append(
            f"检测到 {len(matches)} 次不超过半秒的短动作。眨眼、自然发音和转头也会出现短动作。"
        )
    if pitch:
        if linked and "pitch_hz" in windows[0]:
            diff = windows[1]["pitch_hz"] - windows[0]["pitch_hz"]
            notes.append(
                f"较前窗，选区音高的中位数变化 {diff:+d} Hz。强调、说话人变化或紧张都可能影响音高。"
            )
        else:
            notes.append("音高变化也可能来自重读、提问或换人。")
    elif "audio" in info["request"].get("channels", []):
        notes.append("没有有效音高读数，无法比较语调。")
    return {
        "segment": seg,
        "from_ms": start,
        "to_ms": end,
        "face": face,
        "faces": list(visible),
        "linked": linked,
        "windows": windows,
        "notes": notes,
        "voice": dict(voice),
        "peaks": peaks[:3],
        "pose": pose,
        "marks": marks[:80],
        "total": len(marks),
        "pitch_peak": {"hz": round(max(pitch)[0]), "at_ms": max(pitch)[1]} if pitch else None,
    }
