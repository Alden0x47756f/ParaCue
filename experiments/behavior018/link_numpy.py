"""English association probe. Only NumPy and the standard library are needed at inference."""

from __future__ import annotations

import math
import re
from itertools import pairwise
from zlib import crc32

import numpy as np

VOCAB = 1 << 16
_WORD = re.compile(r"[a-z0-9]+(?:'[a-z0-9]+)*")


def _vocabulary(s):
    return frozenset(s.split())


WH = _vocabulary(
    "what which who why where when how whose whom what's how's who's where's"
)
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
FILL = _vocabulary(
    "ah uh mm er um hmm eh mhm oh well so and but okay ok then now right just yeah"
)
PERSON = _vocabulary("you your you're yours yourself")
SELF = _vocabulary("i i'm i've i'd my me we our we've we're")
HEDGE = _vocabulary(
    "maybe probably possibly actually think guess suppose reckon feel seems perhaps"
)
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


def tokens(text):
    return _WORD.findall((text or "").lower().replace("’", "'"))


def term_ids(words, side):
    x = words[:28] if side == "a" else words[-28:]
    lex = ["w:" + v for v in x] + ["b:" + u + " " + v for u, v in pairwise(x)]
    lex += [f"p{i}:" + v for i, v in enumerate(x[:3])]
    lex += ["last:" + v for v in x[-1:]]
    return sorted({crc32((side + w).encode()) % VOCAB for w in lex})


class Fragment:
    def __init__(self, r):
        self.id = r["id"]
        self.start, self.end = r["start_ms"], r["end_ms"]
        self.speaker = (r.get("speaker_id") or "").strip().casefold()
        self.segment = r.get("segment_id", 0)
        self.words = w = tokens(r.get("text"))
        self.usable = bool(
            w
            and self.speaker not in UNKNOWN
            and self.start < self.end
            and not r.get("stale")
        )
        self.content = set(w) - STOP
        self.length = len(w)
        self.dur = (self.end - self.start) / 1000
        self.grams = {}
        if not self.usable:
            return
        x = w[-36:]
        trim = next((i for i, v in enumerate(x) if v not in FILL), len(x) - 1)
        a, b = (x[trim:] + [""])[:2]
        wh = [i for i, v in enumerate(x) if v in WH]
        inv = [i for i, (v, u) in enumerate(pairwise(x)) if v in AUX and u in SUBJ]
        self.ask = bool(a in WH or (a in AUX and b in SUBJ) or wh and inv)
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
            len(set(x) & PERSON),
            len(set(x) & SELF),
            len(set(x) & HEDGE),
            len(set(x) & FILL),
            a in {"and", "or", "but"},
            a in {"tell", "explain", "describe", "give", "sorry", "pardon"},
            "any" in x,
            "question" in x,
            "or" in x,
            "think" in x,
            "mean" in x,
            "say" in x,
            "know" in x,
            *[
                v in x
                for v in (
                    "what",
                    "why",
                    "who",
                    "where",
                    "when",
                    "how",
                    "which",
                    "do",
                    "is",
                    "can",
                    "did",
                    "does",
                    "are",
                )
            ],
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
            *[
                w[0] == v
                for v in (
                    "yeah",
                    "no",
                    "yes",
                    "i",
                    "it's",
                    "it",
                    "we",
                    "well",
                    "because",
                    "that",
                    "so",
                    "uh",
                    "um",
                    "sorry",
                    "okay",
                )
            ],
        ]

    def hashes(self, side):
        if side not in self.grams:
            self.grams[side] = term_ids(self.words, side)
        return self.grams[side]


def examples(parts, j):
    a = parts[j]
    if not a.usable:
        return
    for i in range(j - 1, max(-1, j - 9), -1):
        q = parts[i]
        if q.segment != a.segment or a.start - q.start > 30000:
            break
        gap = (a.start - q.end) / 1000
        if not q.usable or q.speaker == a.speaker or gap > 12 or q.start >= a.start:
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
            sum(
                p.speaker == q.speaker
                for p in parts[max(0, i - 4, j - 8) : i]
                if p.segment == a.segment
            ),
            sum(
                p.speaker == a.speaker
                for p in parts[max(0, i - 4, j - 8) : i]
                if p.segment == a.segment
            ),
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
        yield i, timing, lexical, q, a


def _tree(x, d):
    # One array row per boosting stage. No dependency on sklearn at inference.
    branch = d["feature"]
    leaf = d["leaf"]
    offset = d["bias"][0]
    score = np.empty(len(x))
    for start in range(0, len(x), 1024):
        part = x[start : start + 1024]
        r = np.arange(len(part))[:, None]
        tree = np.arange(len(branch))[None, :]
        node = np.zeros((len(part), len(branch)), dtype=np.int32)
        for _ in range(int(d["depth"][0])):
            idx = tree, node
            yes = part[r, branch[idx]] <= d["threshold"][idx]
            node = np.where(yes, d["left"][idx], d["right"][idx])
        score[start : start + len(part)] = offset + leaf[tree, node].sum(axis=1)
    return score


def score(d, x, terms=None):
    """Return association scores on ordered, competing candidate pairs."""
    x = np.asarray(x, dtype=np.float32)
    out = []
    if "coef" in d:
        v = x[:, : len(d["coef"])] @ d["coef"] + d["intercept"][0]
        if "hash" in d:
            if terms is None:
                raise ValueError("missing lexical terms")
            v += np.asarray([d["hash"][i].sum() for i in terms])
        out.append(v)
    if "feature" in d:
        out.append(_tree(x, d))
    return np.mean(1 / (1 + np.exp(-np.clip(out, -60, 60))), axis=0)


class Linker:
    """Call on the ordered, committed prefix through the candidate answer."""

    def __init__(self, path, threshold):
        with np.load(path, allow_pickle=False) as f:
            self.weights = dict(f)
        self.threshold = threshold

    def suggest(self, rows):
        if not rows or any(
            rows[-1].get(k) for k in ("manual_pair", "question_id", "pair_status")
        ):
            return None
        parts = [Fragment(r) for r in rows[-9:]]
        batch = list(examples(parts, len(parts) - 1))
        if not batch:
            return None
        x = [t + lex for _, t, lex, q, a in batch]
        when = "hash" in self.weights
        ids = (
            [q.hashes("q") + a.hashes("a") for _, _, _, q, a in batch] if when else None
        )
        pred = score(self.weights, x, ids)
        best = int(np.argmax(pred))
        if pred[best] < self.threshold:
            return None
        q, a = batch[best][-2:]
        return {
            "question_id": q.id,
            "answer_id": a.id,
            "score": float(pred[best]),
            "available_ms": max(p.end for p in parts if p.segment == a.segment),
        }
