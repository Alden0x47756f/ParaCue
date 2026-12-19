"""Build a reviewable account without equating visible faces with voices."""

from __future__ import annotations

from collections import Counter, defaultdict

from .observations import merge
from .response_features import STEP
from .response_model import MIN_SECONDS, WINDOW, compare
from .transitions import within

SMILE_MIN = 0.70

ACTIONS = {
    "brow_raise": "抬眉",
    "lip_press": "抿唇",
    "mouth_corner_raise": "嘴角上扬",
    "mouth_corner_drop": "嘴角下垂",
    "blink": "眨眼",
    "turn": "转头",
    "nod": "点头",
    "hand_at_mouth": "手靠嘴边",
    "hand_at_chin": "手靠下巴",
    "hand_at_cheek": "手靠侧脸",
    "hand_near_face": "手靠近脸",
    "arms_folded": "双臂交叉",
}


def dominant(samples):
    # Count occupied time, not the number of modalities or model frames.
    cells = defaultdict(set)
    for s in samples:
        cells[s.person].add(s.start)
    order = Counter({p: len(b) for p, b in cells.items()}).most_common()
    if not order or len(order) > 1 and order[1][1] * 2 >= order[0][1]:
        return None
    return order[0][0]


def _person(pair, turns, series, requested):
    first, last = pair["answer_ms"], pair["answer_end_ms"]
    rows = [
        t for t in turns if t["id"] in pair["answer_ids"] and t.get("speaker_id") == pair["speaker_id"]
    ]
    known = {
        t["face_id"] for t in rows if t.get("face_id") and t.get("face_ranges") and not t.get("stale")
    }
    visible = [
        s for s in series if min(s.end, last) - max(s.start, first) >= STEP // 2 and s.lane != "voice"
    ]
    person = requested
    flags = []
    if not person and len(known) == 1:
        person = next(iter(known))
    if not person and not known:
        person = dominant(visible)
        if person:
            seen = sum(
                min(t + STEP, last) - max(t, first)
                for t in {s.start for s in visible if s.person == person}
            )
            if seen < min(1000, (last - first) * 0.4) or seen < 0.12 * (last - first):
                flags.append("回答中人物可见时间过短，请选定人脸")
                person = None
    if not person and (visible or known) and not flags:
        flags.append("多个人物可见，可先选择一张人脸")
    # Even a confirmed portion never links the rest of a long answer.
    intervals = [
        (a, b)
        for t in rows
        if t.get("face_id") == person and not t.get("stale")
        for a, b in t.get("face_ranges", [])
        if max(first, a) < min(last, b)
    ]
    linked = bool(
        person
        and not pair.get("unattributed")
        and len(known) == 1
        and any(a <= first and last <= b for a, b in merge(intervals))
    )
    if person and intervals and not linked:
        flags.append("仅部分时段确认声画对应")
    if requested and known and requested not in known:
        flags.append("当前画面人物和已确认的发言人不同")
    if person and not any(s.person == person for s in visible):
        flags.append(f"{person.upper()} 在这一段没有可比画面")
    return person, linked, flags


def _stages(w):
    q, qe, a, ae = w["question_ms"], w["question_end_ms"], w["answer_ms"], w["answer_end_ms"]
    if w["pair_status"] == "window":
        yield "answer", "片段", w["from_ms"], w["to_ms"]
        return
    flat = w["pair_status"] == "exchange"
    yield "before", "此前" if flat else "问前", w["from_ms"], q
    yield "question", "前句" if flat else "提问", q, min(qe, a)
    if a < qe:
        yield "overlap", "重叠" if w["gap_ms"] is not None else "交接", a, min(qe, ae)
        if ae < qe:
            yield "question", "前句" if flat else "提问", ae, qe
    else:
        yield "gap", "间隔" if w["gap_ms"] is not None else "交接", qe, a
    yield "answer", "后句" if flat else "回答", max(a, qe), ae
    yield "after", "此后" if flat else "答后", max(ae, qe), w["to_ms"]


def _observations(actions, series, lo, hi, face):
    if not face:
        return
    for r in actions:
        if r.get("track_id") != face or r["status"] != "ok":
            continue
        t = max(lo, r["start_ms"])
        u = min(hi, max(r["start_ms"] + 1, r["end_ms"]))
        if t >= u:
            continue
        data = r["data"]
        if r["topic"] == "derived.gesture":
            # Being able to see the return is part of this observation.
            # Never use an event clipped by the end of an answer.
            if t == r["start_ms"] and u == r["end_ms"]:
                yield {**data, "derived": True}
            continue
        kind = data.get("kind")
        if kind not in ACTIONS:
            continue
        name = ACTIONS[kind]
        bodily = r["topic"] == "body.action"
        if bodily:
            name += " " + (f"{(u - t) / 1000:.1f} 秒" if u - t >= 100 else "<0.1 秒")
            if u < r["end_ms"]:
                name += "（截尾）"
        if t > r["start_ms"]:
            name += "（延续）"
        yield {
            "label": name,
            "lane": "body" if bodily else "face",
            "start_ms": t,
            "end_ms": u,
            "at_ms": max(t, min(u - 1, data.get("peak_ms") or t)),
        }
    # Preserve a smile from the beginning of a recording even before the
    # reference is available. One second, same trajectory, no missing cells.
    streak = []
    for s in [x for x in series if x.lane == "face" and x.person == face] + [None]:
        valid = s and s.values.get("smile", 0) >= SMILE_MIN
        if streak and (not valid or streak[-1].end != s.start or streak[-1].run != s.run):
            if len(streak) >= 2:
                t, u = streak[0].start, streak[-1].end
                peak = max(streak, key=lambda x: x.values["smile"])
                yield {
                    "label": f"持续笑容 {(u - t) / 1000:.1f} 秒",
                    "lane": "face",
                    "start_ms": t,
                    "end_ms": u,
                    "at_ms": peak.start,
                }
            elif (
                streak[0].values.get("corner", 0) >= 0.24
                and streak[0].values.get("shape_corner", 0) >= 0.24
            ):
                # A short reply may end inside the next bin. Preserve a
                # corroborated half-second as an observation, not an outlier.
                brief = streak[0]
                yield {
                    "label": "短时笑容 0.5 秒",
                    "lane": "face",
                    "start_ms": brief.start,
                    "end_ms": brief.end,
                    "at_ms": brief.start,
                }
            streak = []
        if valid:
            streak.append(s)


def _smile_share(series, face, pair, earliest):
    """How often a smile was visible, separately from its strongest reading.

    A flat smile from frame one is a useful fact about the recording. Use
    only valid, observed half-seconds, never the wall-clock length of a cut.
    Do not combine the answer with the preceding question or the tail.
    """
    if not face:
        return None
    now, past = [], []
    lo = pair["from_ms"]
    first = max(earliest, lo - WINDOW)
    for s in series:
        if s.person != face or s.lane != "face" or "smile" not in s.values:
            continue
        if first <= s.start and s.end <= lo:
            past.append(s)
        elif pair["answer_ms"] <= s.start and s.end <= pair["answer_end_ms"]:
            now.append(s)
    if len(now) * STEP < 2000:
        return None

    def portion(group):
        return sum(s.values["smile"] >= SMILE_MIN for s in group) / len(group)

    current = portion(now)
    previous = portion(past) if len(past) * STEP >= MIN_SECONDS * 1000 else None
    if max(current, previous or 0) < 0.5:
        return None
    return {
        "percent": round(current * 100),
        "visible_ms": len(now) * STEP,
        "prior_percent": round(previous * 100) if previous is not None else None,
        "prior_ms": len(past) * STEP,
    }


def _label(change):
    direction = change["direction"]
    key = change["key"]
    if key in ("corner", "geom_corner"):
        return "嘴角上扬" if direction > 0 else "嘴角回落"
    if key in ("hold", "fold", "response"):
        suffix = "变长" if direction > 0 else "缩短"
    elif key in ("head", "arm"):
        suffix = "加快"
    elif key in ("smile", "press", "brow", "corner"):
        suffix = "增强" if direction > 0 else "减弱"
    else:
        suffix = "升高" if direction > 0 else "降低"
    return change["name"] + suffix


def _summary(t, u, key, changes, marks, visible, face, transitions):
    available = any(t < s.end and s.start < u for s in visible)
    items = [x for x in changes if t <= x["at_ms"] < u]
    # Prefer a different channel over repeated threshold crossings.
    notes = []
    used = set()
    for x in items:
        if x["lane"] not in used:
            notes.append(_label(x))
            used.add(x["lane"])
    for x in transitions:
        if t <= x["at_ms"] < u and x["label"] not in notes:
            notes.append(x["label"])
    shown = [m for m in marks if t < m["end_ms"] and m["start_ms"] < u]
    if face and not available and key not in ("gap", "overlap") and not shown:
        notes.append(f"{face.upper()} 无画面读数")
    for m in sorted(shown, key=lambda x: x["end_ms"] - x["start_ms"], reverse=True):
        label = m["label"].partition(" ")[0]
        if label not in notes:
            notes.append(label)
    if not notes and key in ("gap", "overlap"):
        notes.append(f"{(u - t) / 1000:.2f} 秒")
    if not notes:
        notes.append("可见，未标出持续变化" if available else "暂无可比读数")
    return "、".join(notes[:3])


def _pattern(result, marks, leaders, pair, linked):
    """Brief reading of one local pattern, never a character or truth score."""
    first = leaders[0]
    at = first["at_ms"]
    keys = {d["key"] for d in leaders}
    turns = result["transitions"]
    if first["key"] in ("smile", "corner", "brow"):
        # Both measurements must refer to one visible interval. Two
        # different shots cannot constitute a single change of expression.
        for drop in turns:
            if (
                drop["key"] != "smile"
                or drop["direction"] > 0
                or not at - 500 <= drop["at_ms"] <= at + 4000
            ):
                continue
            if any(
                b["key"] == "brow" and b["direction"] > 0 and abs(b["at_ms"] - drop["at_ms"]) <= 500
                for b in turns
            ) and not any(g["start_ms"] <= drop["at_ms"] and g["end_ms"] > at for g in result["gaps"]):
                return "笑容减弱时，眉间也收紧了。可能是转向专注，低头或发音也会牵动眉眼。"
    if first["lane"] in ("face", "body"):
        posture = next(
            (
                m
                for m in marks
                if m["lane"] == "body"
                and not m["label"].endswith("相对本人")
                and m["start_ms"] <= at < m["end_ms"]
            ),
            None,
        )
        if posture:
            name = posture["label"].partition(" ")[0]
            if posture["start_ms"] + 1000 < at:
                return f"峰值出现前已经{name}，这个姿势一直保持到峰值。"
            return f"变化附近还出现了{name}，可能在调整姿势。"
    if "response" in keys:
        return "对照问题长度和对方是否说完，判断这次停顿是否可能在组织措辞。"
    if "pitch" in keys or "energy" in keys:
        if linked and set(result["lanes"]) & {"body", "face"}:
            return "画面和声音在相近时间变化，可能是在强调同一句话。"
        if first["lane"] == "voice" and pair["pair_status"] != "window":
            return "先回听这里是否有重读或换气。"
    return ""


def _describe(result, phases, marks, pair, linked):
    if result["status"] != "change":
        title = {"warming": "正在积累个人参照", "missing": "暂无可比读数", "steady": "未见持续偏离"}[
            result["status"]
        ]
        smiles = [m for m in marks if m["label"].startswith(("持续笑容", "短时笑容"))]
        if smiles:
            return title, max(smiles, key=lambda m: m["end_ms"] - m["start_ms"])["label"]
        if result["status"] == "warming":
            names = {"face": "面部", "voice": "独说", "body": "动作"}
            n = result["available"]
            progress = "、".join(f"{label} {n[lane]} 秒" for lane, label in names.items() if lane in n)
            text = "此前可比读数为" + progress + "。" if progress else ""
            return title, text + f"每项至少需要 {MIN_SECONDS} 个有效秒。"
        if result["transitions"]:
            return title, "这一段有短时转折，尚未达到个人偏离的提示条件。"
        return title, ""
    peak = result["peak_ms"]
    phase = next((p["label"] for p in phases if p["start_ms"] <= peak < p["end_ms"]), "片段")
    leaders = result["deviations"][: len(result["lanes"])]
    labels = [_label({**d, "direction": 1 if d["value"] > d["baseline"] else -1}) for d in leaders]
    when = phase + "中" if phase in ("提问", "回答") else phase
    title = ("" if pair["pair_status"] == "window" else when + " ") + labels[0]
    parts = []
    if len(labels) > 1:
        prefix = "附近还可见" if "voice" not in result["lanes"] or linked else "同一时段还记录到"
        parts.append(prefix + "、".join(labels[1:]) + "。")
    if result["recovery_ms"] is not None:
        elapsed = (result["recovery_ms"] - peak) / 1000
        parts.append(f"峰值后 {elapsed:g} 秒，{leaders[0]['name']}回到个人范围。")
    elif result["onset_ms"] is None:
        parts.append("可比读数出现时已偏离，无法定位起点。")
    if pattern := _pattern(result, marks, leaders, pair, linked):
        parts.append(pattern)
    return title, "".join(parts)


def episode(pair, turns, series, pairs, actions, requested, earliest, seg):
    lo, hi = pair["from_ms"], pair["to_ms"]
    current = [s for s in series if lo <= s.start and s.end <= hi]
    face, linked, flags = _person(pair, turns, current, requested)
    if pair.get("unattributed"):
        flags.append("短句前后为同一发言人，已自动续接")
    result = compare(series, pairs, actions, pair, face, earliest)
    if share := _smile_share(series, face, pair, earliest):
        result["smile_share"] = share
    result["transitions"] = within(current, pair, face)
    visible = [s for s in current if s.lane != "voice" and s.person == face]
    marks = sorted(_observations(actions, current, lo, hi, face), key=lambda m: m["start_ms"])
    if result["status"] == "change" and result["deviations"][0]["key"] in ("smile", "corner", "press"):
        peak = result["peak_ms"]
        if any(
            m["lane"] == "body"
            and m["label"].startswith("手靠")
            and m["start_ms"] <= peak < m["end_ms"]
            for m in marks
        ):
            flags.append("峰值时手在脸旁，请核对嘴部是否被遮挡")
    for c in result["changes"]:
        marks.append(
            {
                "label": _label(c) + " 相对本人",
                "lane": c["lane"],
                "at_ms": c["at_ms"],
                "start_ms": c["start_ms"],
                "end_ms": c["end_ms"],
            }
        )
    marks.sort(key=lambda m: m["at_ms"])
    gaps = []
    if face:
        last = lo
        for s in visible:
            if s.start >= last + STEP:
                gaps.append({"start_ms": last, "end_ms": s.start})
            last = max(last, s.end)
        if hi >= last + STEP:
            gaps.append({"start_ms": last, "end_ms": hi})
    phases = [
        {
            "key": k,
            "label": label,
            "start_ms": t,
            "end_ms": u,
            "summary": "无法确定应答间隔"
            if k == "gap" and pair["gap_ms"] is None
            else _summary(t, u, k, result["changes"], marks, visible, face, result["transitions"]),
        }
        for k, label, t, u in _stages(pair)
        if t < u
    ]
    result["gaps"] = gaps
    title, meaning = _describe(result, phases, marks, pair, linked)
    return dict(
        pair,
        segment_id=seg,
        face=face,
        linked=linked,
        flags=flags,
        phases=phases,
        title=title,
        meaning=meaning,
        observations=marks,
        **result,
    )
