"""Optional desktop presentation for the other people visible during a reply.

This layer only exposes already measured reactions. It never assigns a speaker,
joins signals across people, or turns an absolute observation into an outlier.
"""

from __future__ import annotations

from collections import defaultdict

from .response_story import episode


def _highlight(item):
    # Don't use the leading context as the reason to show a second clip.
    start = item["question_ms"]
    marks = [m for m in item["observations"] if m["lane"] != "voice" and m["end_ms"] > start]
    sustained = [m for m in marks if m["label"].startswith(("持续笑容", "短时笑容"))]
    body = [m for m in marks if m["lane"] == "body" and m["label"].startswith(("手靠", "双臂交叉"))]
    changes = [m for m in marks if m["label"].endswith("相对本人")]
    visible = [m for m in marks if m.get("derived")]
    local = [m for m in item["transitions"] if m["lane"] != "voice"]
    for choices in (sustained, body, changes, local, visible):
        if choices:
            mark = max(choices, key=lambda m: m["end_ms"] - m["start_ms"])
            return mark["label"].partition(" ")[0], max(start, mark["at_ms"])
    return None


def enrich(main, w, turns, series, pairs, actions, pinned, earliest, segment):
    if w["pair_status"] == "window" and main["status"] != "change":
        if hint := _highlight(main):
            main["title"] = hint[0]
        elif main["transitions"]:
            # An audio-only clip must be reachable from the local changes
            # index, but a shared voice cannot single out another face.
            main["title"] = main["transitions"][0]["label"]
    if pinned:
        return
    seen = defaultdict(set)
    for s in series:
        if (
            s.person != main["face"]
            and s.lane != "voice"
            and w["question_ms"] <= s.start
            and s.end <= w["to_ms"]
        ):
            seen[s.person].add(s.start)
    # Keep the two most visible alternatives. A rare extra face can still
    # be selected explicitly via the full list of tracks.
    order = sorted(seen, key=lambda f: (-len(seen[f]), min(seen[f]), f))
    others = []
    for face in order[:2]:
        if len(seen[face]) < 2:
            continue
        row = episode(w, turns, series, pairs, actions, face, earliest, segment)
        hint = _highlight(row)
        if hint is None:
            if w["pair_status"] == "window":
                continue
            hint = "可见画面", min(seen[face])
        # The same voice is displayed separately on the common clock. It
        # cannot be the reason to tag another face as having changed.
        changed = any(c["lane"] != "voice" for c in row["changes"])
        others.append(
            {"face": face, "title": hint[0], "at_ms": hint[1], "changed": changed, "episode": row}
        )
    if others:
        main["others"] = others


def show_clip(item):
    # These are inspectable observations, not new "marked changes".
    return bool(item.get("others") or item["transitions"] or _highlight(item))
