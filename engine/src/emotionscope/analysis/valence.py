"""Frozen three-way clip models. Branches are independent until the final blend."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path

import numpy as np

from ..contracts import ServiceError

CHECKPOINT = Path(__file__).with_name("segment_v1.json")
SHA256 = "6475f39596dac7140904bba2b42bc0ee632333cdd491767f7679bb20b7742419"
CUES = tuple(
    frozenset(group.split())
    for group in (
        (
            "谢谢 感谢 多谢 喜欢 爱你 高兴 开心 快乐 幸福 漂亮 优秀 不错 好看 太好 好的 好棒 棒 厉害 很好 "
            "赞 太美 真好 真棒 恭喜 愿意 满意 温柔 可爱 成功 支持 一起 欢迎 哈哈 期待 惊喜 真是太好 完美 太对 太牛"
        ),
        (
            "讨厌 混蛋 垃圾 恶心 该死 可恶 痛苦 难受 后悔 受够 生气 可怜 恨 丢人 失望 不好 倒霉 伤心 死 滚 怕 "
            "烦 笨 傻 伤 难过 够了 闭嘴 骗 气死 难看 赔 错 糟糕 可惜 愁 胡说 放屁 有病 不行 太差 差劲 真是的"
        ),
        "别 不 没 无 未 非 哪 什么 怎么 为何 为什么 难道 你还 不能 谁 凭什么 敢 又 从来 根本 到底 居然",
        "很 太 最 真的 非常 特别 多么 这么 那么 好 真 更 好不 可真 实在 简直 永远 太过 一定 必须 竟然 真是 总是 都",
    )
)


@lru_cache(maxsize=1)
def weights():
    try:
        raw = CHECKPOINT.read_bytes()
        if hashlib.sha256(raw).hexdigest() != SHA256:
            raise ValueError("segment checkpoint")
        pack = json.loads(raw)
    except (ValueError, OSError) as exc:
        raise ServiceError("COMPARISON_FAILED", "本地声画模型缺失或校验失败。", 409) from exc
    for model in pack["models"].values():
        for field in ("w", "b", "center", "scale"):
            model[field] = np.asarray(model[field], float)
    lexicon = pack["lexicon"]
    lexicon["idf"] = np.asarray(lexicon["idf"])
    return pack["models"], lexicon


def normalize(text):
    return "".join(re.findall(r"[\u3400-\u9fffA-Za-z0-9]+", text.lower()))


def text_features(text, lexicon):
    pos, neg, deny, intense = [sum(text.count(w) for w in group) for group in CUES]
    lex = np.array(
        [
            min(2, pos),
            min(2, neg),
            min(3, deny),
            min(2, intense),
            np.clip(pos - neg, -2, 2),
            int(bool(re.search(r"(.)\1", text))),
            int(text.endswith(("吗", "呢", "啊", "呀", "吧"))),
            np.log1p(len(text)),
        ],
        float,
    )
    vocab = lexicon["vocab"]
    counts = Counter(text[j : j + k] for k in (1, 2, 3) for j in range(len(text) - k + 1))
    tf = np.zeros(len(vocab))
    for word, count in counts.items():
        if word in vocab:
            tf[vocab[word]] = 1 + np.log(count)
    tf *= lexicon["idf"]
    return lex, 5 * tf / max(np.linalg.norm(tf), 1e-12)


def stats(x):
    """Mean, SD, peak and last versus first third in the trained channel order."""
    x = np.asarray(x, np.float32)
    n = max(1, len(x) // 3)
    return np.hstack((x.mean(0), x.std(0), x.max(0), x[-n:].mean(0) - x[:n].mean(0)))


def visual_features(rows, scores):
    return stats(np.column_stack((scores, np.asarray(rows)[:, [9, 11, 12, 16, 18, 23, 24, 27, 28]])))


def _acoustic_stats(x):
    if not len(x):
        return np.zeros(7)
    n = max(1, len(x) // 3)
    lo, mid, hi = np.quantile(x, [0.1, 0.5, 0.9])
    return np.array(
        [
            lo,
            mid,
            hi,
            hi - lo,
            x.std(),
            np.abs(np.diff(x, prepend=x[0])).mean(),
            x[-n:].mean() - x[:n].mean(),
        ]
    )


def acoustic_features(blocks, spans):
    """Aligned 32 ms (speech, probability, dBFS, Hz) blocks and clipped tone intervals."""
    if len(blocks) < 2:
        return None
    w = np.asarray(blocks, float)
    speech = w[:, 0] > 0
    if not speech.any():
        return None
    rms = np.nan_to_num(w[:, 2], nan=-90.0).clip(-90.0, 0)
    f = np.nan_to_num(w[:, 3])
    f0 = 12 * np.log2(f[f > 0] / 150.0)
    counts = np.zeros(8)
    labels = {"happy": 0, "angry": 1, "fear": 2, "disgust": 2, "sad": 3, "neutral": 4, "unknown": 5}
    for start, end, data in spans:
        ratio = (end - start) / (32 * len(w))
        label = data.get("label", "unknown")
        if label in labels:
            counts[labels[label]] += ratio
        events = {str(v).lower() for v in data.get("events", [])}
        counts[6] += ratio * int("laughter" in events)
        counts[7] += ratio * int(bool({"bgm", "music"} & events))
    return np.hstack(
        (
            counts,
            _acoustic_stats(rms[speech]),
            _acoustic_stats(f0),
            speech.mean(),
            np.mean(f > 0),
            w[:, 1].mean(),
            w[:, 1].std(),
            np.diff(speech).mean(),
            np.log1p(len(w)),
        )
    )


def _branch(model, values, tf=None):
    x = ((values - model["center"]) / model["scale"]).clip(-5, 5)
    if tf is not None:
        x = np.concatenate((x, tf))
    y = model["w"] @ x + model["b"]
    p = np.exp(y - y.max())
    if not np.isfinite(p).all():
        raise ServiceError("COMPARISON_FAILED", "声画读数异常，请换一段。", 409)
    return p / p.sum()


def score(
    v=None,
    extra=None,
    a=None,
    text="",
    *,
    smile=None,
    visual="absent",
    combine=True,
    negative_fraction=None,
):
    """One prediction per available branch, never a synthetic neutral vote.

    V0 uses just the workbench's 64 statistics. A missing Deep32 readout is
    never passed to V1 as a 44-dimensional zero vector.
    """
    models, lexicon = weights()
    parts = {}
    text = normalize(text)
    model = None
    if v is not None:
        model = "V0" if extra is None else "V1"
        parts["V"] = _branch(models[model], v if extra is None else np.concatenate((v, extra)))
    if a is not None:
        parts["A"] = _branch(models["A"], a)
    if text:
        lex, tf = text_features(text, lexicon)
        parts["T"] = _branch(models["T"], lex, tf)
        if a is not None:
            parts["AT"] = _branch(models["AT"], np.concatenate((a, lex)), tf)
    if negative_fraction is None and a is not None:
        negative_fraction = a[1] + a[3]
    cue = bool(a is not None and negative_fraction > 0.15)
    known = bool(a is not None and a[:5].sum() > 0)
    right = next((parts[k] for k in ("AT", "A", "T") if k in parts), None)
    face = parts.get("V")
    conflict = bool(face is not None and right is not None and face.argmax() != right.argmax())
    share = base = adjusted = None
    if face is not None and right is not None:
        if combine:
            base = adjusted = (face + right) * 0.5
            if "AT" in parts:
                share = 0.5
                if cue and conflict and right.argmax() == 0:
                    share = 0.72
                    adjusted = (1 - share) * face + share * right
    elif combine or face is not None:
        base = adjusted = face if face is not None else right
    return {
        "branches": {key: value.tolist() for key, value in parts.items()},
        "baseline": base.tolist() if base is not None else None,
        "adjusted": adjusted.tolist() if adjusted is not None else None,
        "voice_share": share,
        "visual": "ok" if model else visual,
        "vision_model": model,
        "smile": smile if model == "V1" else None,
        "tone_known": known,
        "cue": cue,
        "conflict": conflict if combine and face is not None and right is not None else None,
    }
