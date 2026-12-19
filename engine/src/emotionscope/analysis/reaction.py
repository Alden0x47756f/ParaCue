"""Read-only, time-bounded local reactions. No transcript, language model or truth label."""

from __future__ import annotations

import re
from collections import Counter
from statistics import median

from ..contracts import Query, ServiceError
from ..vision.temporal import preferred
from . import personal
from .contrast import bounds
from .observations import _smiles, duration, intersection, tracks

TOPICS = [
    "face.box",
    "face.expression",
    "face.action",
    "body.action",
    "audio.expression",
    "audio.prosody",
    "system.quality",
]
# Alternatives are intentionally non-exclusive. Brief actions are not
# evidence of an involuntary expression, let alone an untruth.
GUIDE = {
  "brow_raise": "表示强调观点、表达惊讶或对信息感到意外；可视为高唤醒/质疑信号。",
  "lip_press": "抿嘴可能是在斟酌措辞，也可能只是发音时短暂闭唇。可以对照声音回看。",
  "mouth_corner_raise": "表示愉悦、礼貌性微笑或克制性轻蔑；若眼周无收缩，判定为表演性/社交性微笑。",
  "mouth_corner_drop": "表示不悦、失望、疲惫或情绪低落；在扫描中视为负性情绪与能量下降信号。",
  "blink": "表示注意力波动、压力唤醒、疲劳或眼干；眨眼频率异常判定为唤醒/紧张辅助指标。",
  "turn": "表示注意力转移、回避直视、分心或调整观看角度；可视为视线回避信号。",
  "nod": "表示认同、确认、示意继续或迎合；频繁点头判定为顺从/紧张性配合动作。",
  "hand_at_mouth": "表示抑制言语、紧张、自我安抚或遮掩口部反应；在测谎语境中视为掩饰/克制信号。",
  "hand_at_chin": "可能在思考，也可能只是用手支撑头部。可以回看提问前是否已经托着下巴。",
  "hand_at_cheek": "表示无聊、疲劳、走神或需要支撑头部；在扫描中视为参与度下降信号。",
  "hand_near_face": "表示自我安抚、紧张、思考或习惯性调整；高频出现判定为压力/不适辅助信号。",
  "arms_folded": "表示防御、保留意见、封闭姿态或舒适性调整；在冲突语境中视为对抗/保留信号。",
  "smile": "表示愉悦、满足、社交礼貌或缓和气氛；无眼周收缩时判定为表演性微笑。",
  "angry": "表示挫败、敌意、被冒犯或高唤醒状态；在扫描中视为攻击性/高压力信号。",
  "sad": "表示失落、低能量、共情反应或情绪压抑；在扫描中视为负性情绪与低唤醒信号。",
  "happy": "表示积极情绪、满足、愉悦或社交性表达；"
}


def _facial_runs(rows, face, start, end):
    samples = []
    raw = None
    for r in rows:
        t = r["start_ms"]
        if t < start or t >= end:
            continue
        if (
            r["topic"] == "system.quality"
            and r.get("reason") in personal.BREAKS
            and r.get("track_id") in (None, face)
        ):
            samples.append((t, None))
        if r["topic"] == "face.box" and r.get("track_id") in (None, face) and r["status"] != "ok":
            samples.append((t, None))
        if r["track_id"] == face and r["topic"] == "face.expression":
            source = r.get("source_track_id", face)
            if raw is not None and source != raw:
                samples.append((t, None))
            raw = source
            samples.append((t, r["data"].get("dynamics") if r["status"] == "ok" else None))
    # Database order within the same millisecond depends on the event id.
    # Always apply a boundary before the first sample of the new shot.
    samples.sort(key=lambda p: (p[0], p[1] is not None))
    return _smiles(samples)


def attributions(rows, face, start, end):
    """Timed cues shared with the optional statement reviewer, with no model-generated meanings."""
    marks = []
    for r in rows:
        topic = r["topic"]
        if r["status"] != "ok" or topic not in ("body.action", "face.action", "audio.expression"):
            continue
        voice = topic == "audio.expression"
        if not voice and (not face or r["track_id"] != face):
            continue
        d = r["data"]
        kind = d.get("label") if voice else d.get("kind")
        if not kind or (voice and kind not in ("angry", "sad", "happy")):
            continue
        a, b = r["start_ms"], r["end_ms"]
        clip = intersection(start, end, a, max(a + 1, b))
        if not clip:
            continue
        at = d.get("peak_ms", clip[0])
        marks.append(
            {
                "channel": topic.split(".")[0],
                "kind": kind,
                "at_ms": min(clip[1] - 1, max(clip[0], at)),
                "from_ms": clip[0],
                "to_ms": clip[1],
                "continued": a < start,
                "brief": topic == "face.action" and 0 < b - a <= 500,
            }
        )
    if face:
        for a, b in _facial_runs(rows, face, start, end):
            marks.append(
                {
                    "channel": "face",
                    "kind": "smile",
                    "at_ms": a,
                    "from_ms": a,
                    "to_ms": b,
                    "brief": False,
                    "continued": False,
                }
            )
    return sorted(marks, key=lambda v: (v["at_ms"], v["channel"], v["kind"]))


def _phase(rows, face, lo, hi):
    expressions = []
    pitch = []
    for r in rows:
        if r["status"] != "ok" or not lo <= r["start_ms"] < hi:
            continue
        d = r["data"]
        if r["topic"] == "face.expression" and face and r["track_id"] == face:
            expressions.append(preferred(d)["scores"])
        elif r["topic"] == "audio.prosody" and r["end_ms"] <= hi and d.get("f0_hz"):
            pitch.append(d["f0_hz"])
    scores = personal.average(expressions)
    top = sorted(scores, key=scores.get, reverse=True)[:2]
    return {
        "from_ms": lo,
        "to_ms": hi,
        "n": len(expressions),
        "scores": {k: round(scores[k], 4) for k in top},
        "pitch_hz": round(median(pitch)) if len(pitch) >= 4 else None,
    }


def _reading(marks, comparison, face, flags, support, speakers):
    smiles = [r for r in marks if r["kind"] == "smile"]
    others = [r for r in marks if r["kind"] in ("angry", "sad")]
    overlap = duration(
        span
        for r in smiles
        for v in others
        if (span := intersection(r["from_ms"], r["to_ms"], v["from_ms"], v["to_ms"]))
    )
    if "absent" in flags:
        return "选中人物未出镜", "请换一段能看见此人的画面，或改选当前画面中的人物。"
    if not face and "multiple" in flags:
        return "请选择观察对象", "这段出现了多张脸，先选定一条轨迹再查看表情与动作。"
    if overlap:
        return (
            "笑容与偏负语气同时出现",
            f"重叠 {overlap / 1000:.2f} 秒。可能是礼貌回应或在缓和气氛，也可能一人在笑、另一人在说话。先核对声音来自谁。",
        )
    if support and duration((r["from_ms"], r["to_ms"]) for r in smiles) >= 0.60 * support:
        return (
            "笑容持续出现",
            "这段画面里的笑容较稳定。可能是习惯性的谈话表情，也可能在维持交流气氛。稳定本身不说明动机。",
        )
    if comparison and comparison["changes"]:
        change = comparison["changes"][0]
        names = {
            "angry": "生气",
            "disgust": "厌恶",
            "fear": "恐惧",
            "happy": "愉快",
            "sad": "悲伤",
            "neutral": "中性",
            "surprise": "惊讶",
            "smile": "笑容",
        }
        kind = change["key"]
        up = change["delta"] > 0
        title = names.get(kind, kind) + "分数" + ("上升" if up else "下降")
        if kind in ("happy", "smile"):
            detail = "可能在回应对方或放松表情。回看变化是否只出现在发音瞬间。"
        elif kind == "neutral":
            detail = "可见表情可能在收敛。" if up else "表情变化可能变得更明显。"
            detail += "注意讲话幅度及头部朝向是否也发生了变化。"
        else:
            detail = (
                "可能出现短暂的情绪变化。先对照眨眼、说话和低头动作，排除表情模型受角度或口形影响。"
            )
        return title, detail
    candidates = [r for r in marks if r["kind"] != "blink"]
    if candidates:
        cue = max(
            candidates,
            key=lambda r: (r["channel"] != "audio", r["kind"] == "smile", r["to_ms"] - r["from_ms"]),
        )
        caption = {
            "brow_raise": "抬眉",
            "lip_press": "抿嘴",
            "mouth_corner_raise": "嘴角上扬",
            "mouth_corner_drop": "嘴角下压",
            "turn": "转头",
            "nod": "点头",
            "hand_at_mouth": "手靠嘴边",
            "hand_at_chin": "手靠下巴",
            "hand_at_cheek": "手靠侧脸",
            "hand_near_face": "手靠近脸",
            "arms_folded": "双臂交叉",
            "smile": "出现笑容",
            "happy": "语气偏愉快",
            "sad": "语气偏悲伤",
            "angry": "语气偏生气",
        }
        title = caption.get(cue["kind"], "动作变化")
        if cue["continued"]:
            title += " 从选段前延续"
        elif cue["brief"]:
            title += " 短时"
        cue["highlight"] = True
        return title, GUIDE.get(cue["kind"], "请结合动作出现时的情境核对。")
    if comparison and comparison["center"]:
        return "未见明显偏移", "这段与同一轨迹此前的读数接近。持续保持的表情仍会计入当前读数。"
    if face or speakers:
        return "暂时缺少可比较的变化", "可查看原始读数，或选择同一人物连续出镜、更长的时段。"
    return "这段没有足够的观测", "请选取已分析、人物清晰可见或有声音的范围。"


def observe(store, sid, args):
    seg, lo, hi = (args.get(k) for k in ("segment", "from_ms", "to_ms"))
    selected = args.get("face")
    if selected is not None and (
        not isinstance(selected, str) or not re.fullmatch(r"f[1-9]\d{0,8}", selected)
    ):
        raise ServiceError("FACE", "请检查人物编号。", 422)
    info = store.session(sid)
    selected = info.get("face_aliases", {}).get(selected, selected)
    if any(type(v) is not int for v in (seg, lo, hi)) or not 0 <= seg <= info["segment_id"]:
        raise ServiceError("RANGE", "请选择同一连续段。", 422)
    left, right = bounds(store, info, seg)
    if seg == info["segment_id"] and info["status"] != "completed":
        right = min(right, info["progress_ms"])
    if not left <= lo < hi <= right or hi - lo > 600000:
        raise ServiceError("RANGE", "请选择同一连续段中已解析的范围，最长 10 分钟。", 422)
    before, after = max(left, lo - 3000), min(right, hi + 3000)
    seq = info["watermark_seq"]
    q = Query(segment_id=seg, topics=TOPICS, from_ms=before, to_ms=after, limit=1000)
    rows = list(store.iterate(sid, q, workbench=True, watermark=seq))
    active = [r for r in rows if r["start_ms"] < hi and max(r["end_ms"], r["start_ms"] + 1) > lo]
    faces, face, contested = tracks(active, [], selected)
    if face not in faces:
        face = None
    history = personal.preceding(store, sid, seg, lo, seq) if face else []
    comparison = personal.for_slice(active, face, lo, hi, history)
    marks = attributions(active, face, lo, hi)
    flags = []
    if contested and len(faces) > 1:
        flags.append("multiple")
    if any(
        r.get("reason") in personal.BREAKS
        and r.get("track_id") in (None, face)
        or (r["topic"] == "system.quality" and r["status"] == "gap")
        for r in active
    ):
        flags.append("gap")
    if selected and not face:
        flags.append("absent")
    speakers = sorted(
        {
            r["data"]["speaker_id"]
            for r in active
            if r["topic"] == "audio.expression" and r["status"] == "ok" and r["data"].get("speaker_id")
        }
    )
    phases = [_phase(rows, face, a, b) for a, b in [(before, lo), (lo, hi), (hi, after)]]
    counts = Counter(m["channel"] for m in marks)
    title, meaning = _reading(marks, comparison, face, flags, hi - lo, speakers)
    for mark in marks:
        mark["tip"] = GUIDE.get(mark["kind"], "对照相邻画面，核对动作发生的情境。")
    return {
        "segment": seg,
        "from_ms": lo,
        "to_ms": hi,
        "watermark_seq": seq,
        "face": face,
        "faces": faces,
        "speakers": speakers,
        "flags": flags,
        "phases": phases,
        "personal": comparison,
        "marks": marks,
        "counts": dict(counts),
        "title": title,
        "meaning": meaning,
    }
