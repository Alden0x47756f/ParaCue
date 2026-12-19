"""Bounded dialogue exchanges over the corrected turns of one playback segment.

Only explicit user links are confirmed.  An unmarked change of speaker can give
context for a reaction, but is not evidence that someone was asked a question.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from itertools import groupby

from .turns import join_text

_MAX_WINDOW = 180_000
_CONTINUATION = 3_000
_QUESTION_WAIT = 8_000  # Same candidate horizon as turns.link.
_UNKNOWN = {"", "?", "unknown", "unk", "none", "null", "s0", "未知", "未识别"}
# An ASR period can split off a restrictive clause from the preceding
# question. Keep "That is interesting." and unrelated follow-up remarks out.
_QUALIFIER = re.compile(
    r"^(?:(?:that|which|whom|whose|where)\s+(?:[\w'’-]+\s+){2,}"
    r"|(?:我指的是|我说的是|比如说|举个例子来说|具体来说))",
    re.IGNORECASE,
)
_FUNCTION_WORD = re.compile(
    r"(?:[a-z]|an|the|and|or|of|to|is|was|are|were|in|for|at|as|on|by|with|"
    r"的|地|得|就|和|在|是指|一个|这个|就是)[.。,，…]*",
    re.IGNORECASE,
)

# ASR often drops the final question mark. Require a direct question form,
# rather than matching an embedded "I know why" or "when we started".
_INVERSION = (
    r"(?:do|did|does|can|could|would|will|should|have|has|had|is|was|are|were)"
    r"\s+(?:you|he|she|it|they|we|i|that|this|there|the|your|anyone|anybody)\b"
)
# Long ASR fragments can include a lead-in and a question without a full stop.
_AFTER_LEAD = re.compile(
    r"\b(?:why|when|where|who|what|which|how)(?:\s+(?:many|much|long|often|far|old|important))?\s+"
    rf"{_INVERSION}|请问|我想问一下|(?:那(?:么)?|所以|[，,])\s*(?:你们?|您)(?:当时)?(?:是怎么|怎么看|为什么)",
    re.IGNORECASE,
)
_EN = re.compile(
    r"^(?:(?:and|but|so|well|now|okay|ok|then|uh|um)[ ,:]+)*"
    r"(?:"
    rf"{_INVERSION}"
    r"|(?:what|who|where|when|why|how)(?:['’]s|\s+(?:is|are|were|was|happened|happens|makes|made|"
    r"prompted|changed|brought|led|comes|came|about|if|do|does|did|would|could|should|will|can))\b"
    r"|(?:how (?:many|much|long|often|far|old)|tell (?:me|us)|(?:walk|talk) (?:me|us) through)\b"
    r"|(?:why|how|what|who|where|when|why not|how so)[ .!]*$"
    r")",
    re.IGNORECASE,
)
_ZH = re.compile(
    r"^(?:(?:那(?:么)?|然后|所以|嗯|呃|请问|我想问(?:一下)?|也就是说|接下来)[，、, ]*){0,4}"
    r"(?:(?:你们?|您|他们?|她们?|我们|大家|这(?:个|件事)?|那(?:个|件事)?|"
    r"觉得|认为|当时|现在|当初|究竟|到底|又|是|还|能|会|想|有|在|最|的|对|于|来说)[，、, ]*){0,10}"
    r"(?:为什么|为啥|怎么|怎样|如何|什么|谁|哪[个些里儿天种年]|何时|多少|几个|"
    r"能否|可否|是否|是不是|能不能|可不可以|会不会|有没有|要不要|对不对|说说)"
)
# Interviewers also invite an explanation, example or rebuttal without asking
# a grammatical question. Match direct instructions, not mentions in a story.
_INVITE = re.compile(
    r"^(?:(?:and|but|so|well|now|okay|ok|then|please)[ ,:]+)*"
    r"(?:(?:talk|speak)(?: to (?:me|us))?"
    r"(?: for (?:a|one) (?:minute|moment|second)| a (?:little )?bit| briefly)? about"
    r"|(?:walk|take) (?:me|us) (?:through|back)"
    r"|give (?:me|us) (?:an? |one )?(?:example|sense|reason)"
    r"|help (?:me|us) understand"
    r"|(?:describe|explain)(?: to (?:me|us))? (?:your|the|this|that|how|why|what)"
    r"|make the case (?:for|against)"
    r"|prove (?:me|us|him|her|them|that|this) (?:wrong|right))\b"
    r"|^(?:(?:那么|接下来|不妨|请|麻烦|你们?|您|给我们|给大家|来)[，, ]*){0,5}"
    r"(?:谈一?谈|聊一?聊|讲一?讲|说一?说|举个例子|(?:介绍|分享|解释|描述|回顾|反驳|回应)一下)",
    re.IGNORECASE,
)


def _asks(text):
    text = text.strip().rstrip(" ”’\"'」』。！!")
    if text.endswith(("?", "？", "吗", "呢")) or _INVITE.match(text):
        return True
    sentence = re.split(r"[。！？?!]|[.]\s+", text)[-1].lstrip(" “\"‘'，,")
    return bool(
        _ZH.match(sentence)
        or _EN.match(sentence)
        or _AFTER_LEAD.search(sentence)
        or _INVITE.match(sentence)
    )


def _prompt_start(run):
    """Only a prompt at the handoff can start a new round automatically."""
    last = len(run) - 1
    if _asks(run[last]["text"]):
        return last
    if last:
        prior, tail = run[last - 1], run[last]
        clause = tail["text"].strip()
        if (
            re.search(r"""[?？][ ”’"'」』]*$""", prior["text"])
            and 0 <= tail["start_ms"] - prior["end_ms"] <= 1200
            and tail["end_ms"] - tail["start_ms"] <= 8000
            and _QUALIFIER.match(clause)
            and not re.match(r"^that\s+(?:is|was|would|seems|sounds|means)\b", clause, re.I)
        ):
            return last - 1
    # A question may straddle unpunctuated ASR fragments. Never carry an
    # earlier '?' through a continuation by the same speaker.
    start = last
    while start and not re.search(r"""[。！？?!.][ ”’"'」』]*$""", run[start - 1]["text"]):
        start -= 1
    if start < last and _asks(join_text(run[start:])):
        return start
    return None


def _voice(row):
    span = row.get("speech_ms")
    if (
        isinstance(span, (list, tuple))
        and len(span) == 2
        and all(type(t) is int for t in span)
        and row["start_ms"] <= span[0] < span[1] <= row["end_ms"]
    ):
        return span
    return None


def _end(row):
    span = _voice(row)
    return span[1] if span else row["end_ms"]


def _usable(row):
    speaker = row.get("speaker_id")
    return (
        isinstance(speaker, str)
        and speaker.strip().casefold() not in _UNKNOWN
        and row.get("id")
        and (row.get("text") or "").strip()
        and not row.get("stale")
        and row["end_ms"] > row["start_ms"]
    )


def _continues(valid, missing, following, high):
    """A very short unassigned fragment can interrupt an existing answer.

    Only extend its review interval. Never infer the missing speaker, copy
    their words into someone else's quote or include their acoustic samples.
    """
    if (
        len(valid) < 2
        or missing.get("speaker_id")
        or not missing.get("id")
        or not following
        or not _usable(following)
    ):
        return False
    before = valid[-1]
    if (
        before["speaker_id"] != following["speaker_id"]
        or following["end_ms"] > high
        or following.get("question_id")
        or following.get("pair_status")
        or following.get("manual_pair")
        or any(missing.get(k) for k in ("stale", "edited", "question_id", "pair_status", "manual_pair"))
        or not _FUNCTION_WORD.fullmatch((missing.get("text") or "").strip())
        or not 0 < missing["end_ms"] - missing["start_ms"] <= 800
        or not 0 <= missing["start_ms"] - before["end_ms"] <= 900
        or not 0 <= following["start_ms"] - missing["end_ms"] <= 900
        or following["start_ms"] - before["end_ms"] > 2000
        or any(_voice(t) is None for t in (before, missing, following))
        or min(_end(t) - _voice(t)[0] for t in (before, following)) < 1000
    ):
        return False
    return any(t["speaker_id"] != before["speaker_id"] for t in valid[:-1])


def _window(prompt, answers, qid, status, low, high, following):
    """Keep complete utterances before spending the remaining budget on padding."""
    first = answers[0]
    # Remove optional context before the selected question if it would displace
    # the first answer. Never substitute another question for an explicit link.
    start = 0
    while start < len(prompt) - 1 and _end(first) - prompt[start]["start_ms"] > _MAX_WINDOW:
        start += 1
    qstart = prompt[start]["start_ms"]
    qend = _end(prompt[-1])
    limit = qstart + _MAX_WINDOW
    qspeech, aspeech = _voice(prompt[-1]), _voice(first)
    astart = aspeech[0] if aspeech else first["start_ms"]
    if astart >= limit or qend > limit:
        return None

    count = 1
    while count < len(answers) and _end(answers[count]) <= limit:
        count += 1
    if count < len(answers):
        following = answers[count]["start_ms"]
    tail = _end(answers[count - 1])
    aend = min(tail, limit)
    core = max(aend, qend)
    # A new speaker can interrupt a reply. Shorten the trailing context only,
    # keeping the actual overlap and the measured end of each side.
    before = max(low, qstart - 4000)
    after = max(core, min(high, following, aend + 5000))
    begin = max(before, core - _MAX_WINDOW)
    end = min(after, begin + _MAX_WINDOW)
    quoted = []
    unknown = []
    for row in answers[:count]:
        if quoted and (fragment := row.get("_interruption")):
            unknown.append(fragment)
            quoted.append({"text": "〔发言人未明〕"})
        quoted.append(row)
    return {
        "id": first["id"],
        "question_id": qid,
        "answer_ids": [a["id"] for a in answers[:count]],
        "pair_status": status,
        "speaker_id": first["speaker_id"],
        "question_speaker": prompt[-1]["speaker_id"],
        "question_text": join_text(prompt[start:]),
        "answer_text": join_text(quoted),
        **({"unattributed": unknown} if unknown else {}),
        "from_ms": begin,
        "question_ms": qstart,
        "question_end_ms": qend,
        "answer_ms": astart,
        "answer_end_ms": aend,
        "to_ms": end,
        "gap_ms": aspeech[0] - qspeech[1] if qspeech and aspeech else None,
        "clipped": bool(start or count < len(answers) or tail > limit or begin > before or end < after),
    }


def _runs(rows):
    runs = []
    for row in rows:
        prev = runs[-1][-1] if runs else None
        if (
            prev
            and prev["speaker_id"] == row["speaker_id"]
            and _end(row) > _end(prev)
            and row["start_ms"] - prev["end_ms"] <= _CONTINUATION
            and not (row.get("question_id") or row.get("manual_pair") or row.get("pair_status"))
        ):
            runs[-1].append(row)
        else:
            runs.append([row])
    return runs


def _links(runs, prompts):
    """Resolve actual handoffs and corrections before cutting any reply."""
    location = {row["id"]: (i, j) for i, run in enumerate(runs) for j, row in enumerate(run)}
    for i in range(1, len(runs)):
        first = runs[i][0]
        selected = first.get("question_id")
        status = first.get("pair_status")
        if selected:
            confirmed = status == "confirmed" or first.get("manual_pair")
            source, last = location.get(selected, (-1, -1))
            if source < 0 or source >= i:
                continue
            if not confirmed and (source != i - 1 or last != len(runs[source]) - 1):
                continue
            status = "confirmed" if confirmed else "candidate"
        elif first.get("manual_pair") or status:
            continue
        else:
            source = i - 1
            last = len(runs[source]) - 1
            if prompts[source] is not None:
                status = "candidate"
            elif prompts[i] is not None:
                # A fresh question after an answer is not a reply to that answer.
                continue
            else:
                status = "exchange"
        anchor = runs[source][last]
        if anchor["speaker_id"] == first["speaker_id"] or anchor["start_ms"] >= first["start_ms"]:
            continue
        wait = first["start_ms"] - anchor["end_ms"]
        if status != "confirmed" and wait > (
            _QUESTION_WAIT if status == "candidate" else _CONTINUATION
        ):
            continue
        yield i, source, last, status


def _pairs(rows, low, high):
    runs = _runs(rows)
    prompts = [_prompt_start(run) for run in runs]
    links = list(_links(runs, prompts))
    # An answer can end with a genuine counterquestion. Split only when a
    # different speaker responds to it, or a confirmed link points to it.
    # A withdrawn, stale, missing or late response must not shorten the answer.
    stops = {i: len(runs[i]) for i, *_ in links}
    unpaired = {i for i, _, _, status in links if status == "exchange"}
    for _, source, last, status in links:
        if source in stops and status != "exchange":
            # An adjacency alone is not a known answer. Confirming its last
            # line as the question must not discard the lead-in of that turn.
            if status == "confirmed" and source in unpaired:
                continue
            cue = last if status == "confirmed" else prompts[source]
            if cue:
                stops[source] = min(stops[source], cue)

    for i, source, last, status in links:
        start = stops.get(source, 0)
        prompt = runs[source][start if start <= last else 0 : last + 1]
        reply = runs[i][: stops[i]]
        if stops[i] < len(runs[i]):
            following = runs[i][stops[i]]["start_ms"]
        else:
            following = runs[i + 1][0]["start_ms"] if i + 1 < len(runs) else high
        result = _window(prompt, reply, prompt[-1]["id"], status, low, high, following)
        if result is not None:
            if status == "confirmed" and (source != i - 1 or last != len(runs[source]) - 1):
                # A correct explicit link can skip a turn. Its duration
                # includes speech and is not a comparable response latency.
                result["gap_ms"] = None
            yield result


def build(turns, cuts, left, right) -> list[dict]:
    """Group one review.snapshot segment without mutating or enriching the input.

    Bounds and time points are media milliseconds. Cuts are audio interruptions
    only. Unknown turns cannot start a pairing. A bounded fragment inside
    a reply can be marked separately. No camera cut enters this API.
    """
    if left >= right:
        return []
    edges = sorted({left, right, *(ms for ms in cuts if left < ms < right)})
    ordered = sorted(
        (t for t in turns if t["start_ms"] < right and t["end_ms"] > left),
        key=lambda t: (t["start_ms"], t["end_ms"], t["id"]),
    )
    output = []

    def block(t):
        return t.get("segment_id", 0), max(0, bisect_right(edges, t["start_ms"]) - 1)

    for (_, part), items in groupby(ordered, block):
        low, high = edges[part : part + 2]
        valid = []
        seen = {}
        rows = list(items)
        interruption = None
        for index, row in enumerate(rows):
            if row["id"] in seen:
                continue
            if (
                index + 1 < len(rows)
                and rows[index + 1]["id"] not in seen
                and _continues(valid, row, rows[index + 1], high)
            ):
                interruption = {k: row[k] for k in ("id", "start_ms", "end_ms", "stamp") if k in row}
                continue
            if interruption:
                row = {**row, "_interruption": interruption}
                interruption = None
            link = row.get("question_id")
            prior = seen.get(link)
            bad_link = link and (
                not prior
                or prior["start_ms"] >= row["start_ms"]
                or prior["speaker_id"] == row["speaker_id"]
            )
            if bad_link or not _usable(row) or row["start_ms"] < low or row["end_ms"] > high:
                output.extend(_pairs(valid, low, min(high, row["start_ms"])))
                valid = []
                seen.clear()
                low = max(low, row["end_ms"])
            else:
                seen[row["id"]] = row
                valid.append(row)
        output.extend(_pairs(valid, low, high))
    return output
