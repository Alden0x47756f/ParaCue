"""Optional English prompt suggestion for the turn editor. Never modifies links.

Frozen AMI words-only experiment C, see experiments/behavior018/link_report.md.
"""

from __future__ import annotations

import hashlib
import math
import re
from functools import lru_cache
from io import BytesIO
from itertools import pairwise
from pathlib import Path
from zipfile import BadZipFile
from zlib import crc32

import numpy as np

CHECKPOINT = Path(__file__).with_name("question_hint_v1.npz")
SHA256 = "97c88457efac4964f45441256c1d3d8c7f8332712f50bbd3d8e386b87a02e1cb"
_THRESHOLD = 0.5391354894958387
VOCAB = 1 << 16
_WORD = re.compile(r"[a-z0-9]+(?:'[a-z0-9]+)*")


def _vocabulary(s):
    return frozenset(s.split())


WH = _vocabulary("what which who why where when how whose whom what's how's who's where's")
AUX = _vocabulary(
    "is are was were can could do does did has had have shall should would will must might may isn't aren't don't didn't wouldn't can't"
)
SUBJ = _vocabulary(
    "i you he she we they it the this that there anyone anybody your a all any these those"
)
YES = _vocabulary(
    "yes yeah yep yup okay ok right sure correct exactly absolutely definitely indeed true certainly fine"
)
NO = _vocabulary("no nope nah not never")
FILL = _vocabulary("ah uh mm er um hmm eh mhm oh well so and but okay ok then now right just yeah")
PERSON = _vocabulary("you your you're yours yourself")
SELF = _vocabulary("i i'm i've i'd my me we our we've we're")
HEDGE = _vocabulary("maybe probably possibly actually think guess suppose reckon feel seems perhaps")
STOP = (
    FILL
    | PERSON
    | SELF
    | SUBJ
    | AUX
    | WH
    | YES
    | NO
    | _vocabulary("in then my as like for to with of or at on out from one be been")
)
UNKNOWN = {"", "unk", "unknown", "?", "s0", "none", "null", "未知", "未识别"}
_Q_TERMS = (
    ("any", "question", "or", "think", "mean", "say", "know")
    + ("what", "why", "who", "where", "when", "how", "which")
    + ("do", "is", "can", "did", "does", "are")
)
_A_TERMS = ("yeah", "no", "yes", "i", "it's", "it", "we", "well") + (
    "because",
    "that",
    "so",
    "uh",
    "um",
    "sorry",
    "okay",
)


# A conservative applicability test on each endpoint. ASCII names alone are insufficient.
_ENGLISH = (
    WH
    | AUX
    | YES
    | PERSON
    | SELF
    | HEDGE
    | SUBJ
    | _vocabulary(
        "no the with of for there because like about please just well it's that's don't "
        "time cost price need from would did now got can answer then sure thanks"
    )
) - {"a", "me", "it"}


@lru_cache(maxsize=1)
def _weights():
    try:
        raw = CHECKPOINT.read_bytes()
        if hashlib.sha256(raw).hexdigest() != SHA256:
            return None
        with np.load(BytesIO(raw), allow_pickle=False) as pack:
            return dict(pack)
    except (OSError, ValueError, EOFError, BadZipFile):
        return None


def _english(text, words):
    letters = sum(c.isalpha() for c in text)
    latin = sum(c.isascii() and c.isalpha() for c in text)
    markers = sum(w in _ENGLISH for w in words)
    return letters > 0 and 5 * latin >= 4 * letters and 6 * markers >= len(words)


def _terms(words, side):
    x = words[:28] if side == "a" else words[-28:]
    lex = ["w:" + v for v in x] + ["b:" + u + " " + v for u, v in pairwise(x)]
    lex += [f"p{i}:" + v for i, v in enumerate(x[:3])]
    lex += ["last:" + v for v in x[-1:]]
    return sorted({crc32((side + w).encode()) % VOCAB for w in lex})


class _Fragment:
    def __init__(self, r):
        self.id = r["id"]
        self.start, self.end = r["start_ms"], r["end_ms"]
        self.speaker = (r.get("speaker_id") or "").strip().casefold()
        self.text = r.get("text") or ""
        self.words = w = _WORD.findall(self.text.lower().replace("’", "'"))
        self.usable = bool(
            w and self.speaker not in UNKNOWN and self.start < self.end and self.start >= 0
        )
        self.content = set(w) - STOP
        self.length = len(w)
        self.dur = (self.end - self.start) / 1000
        if not self.usable:
            return
        x = w[-36:]
        seen = set(x)
        trim = next((i for i, v in enumerate(x) if v not in FILL), len(x) - 1)
        a, b = (x[trim:] + [""])[:2]
        wh = [i for i, v in enumerate(x) if v in WH]
        inv = [i for i, (v, u) in enumerate(pairwise(x)) if v in AUX and u in SUBJ]
        self.ask = bool(a in WH or (a in AUX and b in SUBJ) or wh and inv)
        # The feature order is part of the frozen checkpoint.
        self.q = [
            a in WH,
            a in AUX,
            a in AUX and b in SUBJ,
            any(v in WH for v in x[:4]),
            bool(wh),
            bool(inv),
            len(wh),
            len(inv),
            len(x) - wh[-1] if wh else 0,
            len(x) - inv[-1] if inv else 0,
            any(i + 1 < len(x) and x[i + 1] in AUX for i in wh),
            x[-1] in {"right", "yeah", "okay", "it", "then", "or", "you", "not"},
            x[-1] in WH,
            x[-1] in AUX,
            len(seen & PERSON),
            len(seen & SELF),
            len(seen & HEDGE),
            len(seen & FILL),
            a in {"and", "or", "but"},
            a in {"tell", "explain", "describe", "give", "sorry", "pardon"},
            *[v in seen for v in _Q_TERMS],
            *[a == v for v in ("what", "how", "do", "so", "you", "i")],
        ]
        self.a = [
            w[0] in YES,
            w[0] in NO,
            w[0] in SELF,
            w[0] in FILL,
            any(v in YES for v in w[:3]),
            any(v in NO for v in w[:3]),
            any(v in HEDGE for v in w[:5]),
            any(v in SELF for v in w[:3]),
            any(v in AUX for v in w[:3]),
            any(v in WH for v in w[:3]),
            all(v in YES | NO | FILL for v in w[:8]),
            bool(self.content),
            len(self.content),
            any(v.isdigit() for v in w[:5]),
            *[w[0] == v for v in _A_TERMS],
        ]


def _candidates(parts):
    j = len(parts) - 1
    a = parts[j]
    for i in range(j - 1, -1, -1):
        q = parts[i]
        if a.start - q.start > 30000:
            break
        gap = (a.start - q.end) / 1000
        if q.speaker == a.speaker or gap > 12 or q.start >= a.start:
            continue
        between = parts[i + 1 : j]
        others = [t.speaker for t in between]
        shared = len(q.content & a.content)
        timing = [
            gap,
            abs(gap),
            math.log1p(abs(gap)),
            min(0, gap),
            gap < 0,
            gap > 1,
            gap > 3,
            (a.start - q.start) / 1000,
            (a.end - q.end) / 1000,
            q.dur,
            a.dur,
            q.length,
            a.length,
            q.length / (q.dur + 0.2),
            a.length / (a.dur + 0.2),
            j - i,
            j == i + 1,
            len(set(others)),
            others.count(a.speaker),
            others.count(q.speaker),
            sum(s not in (q.speaker, a.speaker) for s in others),
            min(0.0, gap) / max(a.dur, 0.1),
            min(0.0, gap) / max(q.dur, 0.1),
            sum(p.speaker == q.speaker for p in parts[max(0, i - 4) : i]),
            sum(p.speaker == a.speaker for p in parts[max(0, i - 4) : i]),
        ]
        lexical = [
            *q.q,
            *a.a,
            q.ask,
            a.ask,
            q.ask and a.a[0],
            q.ask and a.a[1],
            shared,
            shared / max(1, len(a.content)),
            shared / max(1, len(q.content)),
            shared / max(1, len(a.content | q.content)),
            len(set(q.words[-4:]) & set(a.words[:4])),
            q.words[-1] == a.words[0],
            q.q[0] and a.a[0],
        ]
        yield q, timing + lexical


def _scores(candidates, answer, d):
    # Each row is one possible prompt for the same answer. Tree leaves self-loop.
    x = np.asarray([row for _, row in candidates], dtype=np.float32)
    ids = _terms(answer.words, "a")
    linear = x[:, : len(d["coef"])] @ d["coef"] + d["intercept"][0]
    linear += np.array([d["hash"][_terms(q.words, "q") + ids].sum() for q, _ in candidates])
    row = np.arange(len(x))[:, None]
    tree = np.arange(len(d["feature"]))[None, :]
    node = np.zeros((len(x), tree.size), dtype=np.int32)
    for _ in range(int(d["depth"][0])):
        idx = tree, node
        yes = x[row, d["feature"][idx]] <= d["threshold"][idx]
        node = np.where(yes, d["left"][idx], d["right"][idx])
    boosted = d["bias"][0] + d["leaf"][tree, node].sum(axis=1)
    return np.mean(1 / (1 + np.exp(-np.clip([linear, boosted], -60, 60))), axis=0)


def _context(turns, answer_id, blocked):
    index = next((i for i, t in enumerate(turns) if t["id"] == answer_id), None)
    if index is None:
        return []
    answer = turns[index]
    if answer.get("pair_status") or answer.get("question_id"):
        return []
    parts = []
    for t in reversed(turns[max(0, index - 8) : index + 1]):
        if (
            t.get("segment_id", 0) != answer.get("segment_id", 0)
            or t["id"] in blocked
            or t.get("manual_pair")
            or t.get("stale")
            or t.get("pair_status") == "confirmed"
        ):
            break
        part = _Fragment(t)
        if not part.usable or (parts and part.start > parts[-1].start):
            break
        parts.append(part)
    return parts[::-1]


def suggest(turns: list[dict], answer_id: str, blocked: set[str] | None = None) -> dict | None:
    """Read only the prefix through answer_id. Caller must split at audio cuts.

    Blocked IDs are barriers, including IDs of manually rejected links.
    Return a draft only. An unavailable model leaves the normal editor intact.
    """
    try:
        parts = _context(turns, answer_id, blocked or set())
        if len(parts) < 2 or not _english(parts[-1].text, parts[-1].words):
            return None
        candidates = list(_candidates(parts))
        if not candidates:
            return None
        weights = _weights()
        if weights is None:
            return None
        scores = _scores(candidates, parts[-1], weights)
        best = int(np.argmax(scores))
        question = candidates[best][0]
        if (
            not np.isfinite(scores[best])
            or scores[best] < _THRESHOLD
            or not _english(question.text, question.words)
        ):
            return None
        return {"question_id": question.id, "answer_id": answer_id}
    except (
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        OverflowError,
        AttributeError,
        FloatingPointError,
    ):
        return None
