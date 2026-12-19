"""Synthetic English snippets, no session database or external dataset needed."""

from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pytest

from emotionscope.analysis import question_hint as hint


def row(key, speaker, text, start, end):
    return {
        "id": key,
        "speaker_id": speaker,
        "text": text,
        "segment_id": 2,
        "start_ms": start,
        "end_ms": end,
        "question_id": None,
        "pair_status": None,
    }


def dialogue():
    return [
        row("q", "s1", "Is it working", 0, 1400),
        row("aside", "s3", "Well", 650, 1000),
        row("a", "s2", "Yes.", 1500, 2250),
    ]


WANT = {"question_id": "q", "answer_id": "a"}


def test_draft_uses_corrected_text_and_stops_at_selected_turn():
    rows = dialogue()
    rows[0].update(original="That is a good idea", edited=True, manual_pair=False)
    rows[-1].update(original_speaker="s1", edited=True, manual_pair=False)
    rows.append({"id": "later", "stale": True})  # Invalid after the target should be irrelevant.
    before = deepcopy(rows)
    assert hint.suggest(rows, "a") == WANT
    assert rows == before
    assert hint.suggest(rows, "absent") is None
    rows[0]["text"] = "That is a good idea"
    assert hint.suggest(rows, "a") is None


def test_excludes_existing_link_or_manually_cleared_answer():
    for flag in (
        {"pair_status": "candidate"},
        {"question_id": "earlier"},
        {"manual_pair": True},
        {"pair_status": "confirmed"},
        {"stale": True},
    ):
        rows = dialogue()
        rows[-1].update(flag)
        assert hint.suggest(rows, "a") is None


@pytest.mark.parametrize(
    "change",
    [
        {"speaker_id": None},
        {"speaker_id": "s0"},
        {"speaker_id": "未知"},
        {"speaker_id": "Unknown"},
        {"manual_pair": True},
        {"stale": True},
        {"pair_status": "confirmed"},
        {"segment_id": 7},
        {"text": ""},
        {"end_ms": 0},
    ],
)
def test_cannot_cross_uncertain_or_manual_boundary(change):
    rows = dialogue()
    rows[1].update(change)
    assert hint.suggest(rows, "a") is None


def test_blocked_ids_are_barriers_but_do_not_disable_newer_dialogue():
    rows = dialogue()
    for turn in rows:
        assert hint.suggest(rows, "a", {turn["id"]}) is None
    rows.insert(0, row("before", "s3", "Earlier", 0, 140))
    assert hint.suggest(rows, "a", {"before"}) == WANT


def test_temporal_speaker_and_window_limits():
    q, _, a = dialogue()
    assert hint.suggest([q, a], "a") == WANT
    assert hint.suggest([q, {**a, "speaker_id": "S1"}], "a") is None
    assert hint.suggest([q, {**a, "start_ms": 0}], "a") is None
    assert hint.suggest([q, {**a, "start_ms": 13500, "end_ms": 13900}], "a") is None
    assert hint.suggest([q, {**a, "segment_id": 3}], "a") is None
    filler = [row(f"f{i}", "s2", "Yes", 100 + i * 150, 200 + i * 150) for i in range(8)]
    assert hint.suggest([q, *filler, a], "a") is None


def test_language_filter_checks_both_ends_not_just_latin_script():
    q, _, a = dialogue()
    assert hint.suggest([{**q, "text": "Is everything ready"}, a], "a") == WANT
    for text in (
        "你好",
        "请问这里的演示片段 Is it working 能和中文一起识别吗",
        "Combien ça coûte",
        "123",
    ):
        assert hint.suggest([{**q, "text": text}, a], "a") is None
    for text in ("当然", "是的这个计划当前确实可以执行 Yes", "Bien sûr", "123"):
        assert hint.suggest([q, {**a, "text": text}], "a") is None


def test_checkpoint_missing_or_corrupt_does_not_break_editor(monkeypatch):
    original = hint.CHECKPOINT
    broken = Mock()
    try:
        hint._weights.cache_clear()
        monkeypatch.setattr(hint, "CHECKPOINT", broken)
        broken.read_bytes.side_effect = FileNotFoundError
        assert hint.suggest(dialogue(), "a") is None
        hint._weights.cache_clear()
        broken.read_bytes.side_effect = None
        broken.read_bytes.return_value = b"not a checkpoint"
        assert hint.suggest(dialogue(), "a") is None
        hint._weights.cache_clear()
        monkeypatch.setattr(hint, "CHECKPOINT", original)
        assert hint.suggest(dialogue(), "a") == WANT
    finally:
        hint._weights.cache_clear()


def test_numpy_parity_with_frozen_research_implementation():
    # The independent implementation needs only NumPy. No AMI files, text, or model training.
    folder = Path(__file__).resolve().parents[2] / "experiments/behavior018"
    spec = spec_from_file_location("link_reference", folder / "link_numpy.py")
    ref = module_from_spec(spec)
    spec.loader.exec_module(ref)
    model = ref.Linker(folder / "results/link/blend.npz", 0.5391354894958387)
    cases = [
        dialogue(),
        [row("q", "x", "Is everything ready", 0, 1400), row("a", "y", "Yes", 1500, 2250)],
    ]
    rows = []
    for i, phrase in enumerate(
        ("The box is empty", "I have a plan", "How much is it", "I think so") * 4
    ):
        rows.append(row(str(i), f"s{i % 3 + 1}", phrase, 450 * i, 450 * i + 700))
        if i:
            cases.append(rows.copy())
    for items in cases:
        key = items[-1]["id"]
        parts = hint._context(items, key, set())
        candidates = list(hint._candidates(parts))
        actual = hint._scores(candidates, parts[-1], hint._weights())
        source = [ref.Fragment(t) for t in items[-9:]]
        pairs = list(ref.examples(source, len(source) - 1))
        original = ref.score(
            model.weights,
            [t + x for _, t, x, _, _ in pairs],
            [q.hashes("q") + a.hashes("a") for _, _, _, q, a in pairs],
        )
        np.testing.assert_allclose(actual, original, rtol=0, atol=1e-12)
        result = model.suggest(items)
        expect = {k: result[k] for k in WANT} if result else None
        assert hint.suggest(items, key) == expect
