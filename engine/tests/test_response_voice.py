"""Synthetic source-time rows only. No session, media or model is opened."""

from __future__ import annotations

from copy import deepcopy

import pytest

from emotionscope.analysis.response_voice import blocks
from emotionscope.analysis.turns import Conversation


def event(topic, a, b, **data):
    return {
        "segment_id": 0,
        "track_id": "a1",
        "topic": topic,
        "status": "ok",
        "event_id": f"{topic}:{a}",
        "rev": 1,
        "start_ms": a,
        "end_ms": b,
        "data": data,
    }


def voice(a=0, b=500, speaker="s1"):
    return event("audio.expression", a, b, speaker_id=speaker, solo_ms=[[a, b]], events=[])


def turn(*lines):
    return {
        "id": "turn-" + lines[0]["event_id"],
        "segment_id": 0,
        "start_ms": lines[0]["start_ms"],
        "end_ms": lines[-1]["end_ms"],
        "speaker_id": lines[0]["data"]["speaker_id"],
        "members": [
            {"id": r["event_id"], "rev": r["rev"], "start_ms": r["start_ms"], "end_ms": r["end_ms"]}
            for r in lines
        ],
    }


def frames(a=0, b=500, step=50, pitch=150, energy=-24, speech=True, source="fixture"):
    for t in range(a, b, step):
        end = min(t + step, b)
        yield event("audio.vad", t, end, speech=speech)
        yield {
            **event("audio.prosody", t, end, f0_hz=pitch, rms_dbfs=energy, pause_ms=950),
            "source": source,
        }


def ordered(rows):
    return iter(sorted(rows, key=lambda r: (r["start_ms"], r["topic"])))


def test_actual_edited_conversation_joins_members_not_caption_or_raw_speaker():
    conversation = Conversation()
    rows = [voice(0, 400), voice(500, 1000), *frames(0, 1000)]
    for a, b in [(0, 400), (500, 1000)]:
        rows.append(event("speech.text", a, b, text="一句话", final=True, speaker_id="s1"))
    for row in ordered(rows):
        conversation.append(row)
    (first,) = conversation.read(0, 1000, {"rev": 0, "items": {}})
    edits = {"0/" + first["id"]: [{"stamp": first["stamp"], "speaker_id": "s2"}]}
    current = conversation.read(0, 1000, {"rev": 1, "items": edits})
    assert current[0]["speaker_id"] == "s2" and len(current[0]["members"]) == 4
    original = deepcopy((current, rows))
    result = blocks(current, ordered(rows), 0, 1000)
    assert result == {
        "s2": [
            {
                "start_ms": a,
                "end_ms": a + 500,
                "turn_id": first["id"],
                "valid_ms": ms,
                "values": {"pitch": 150.0, "energy": -24.0},
            }
            for a, ms in [(0, 400), (500, 500)]
        ]
    }
    assert (current, rows) == original


def test_full_global_cells_do_not_extend_to_future_or_read_past_the_watermark():
    v = voice(100, 1450)

    def streamed():
        yield from ordered([v, *frames(100, 1450)])
        yield {"start_ms": 1450}  # Only the next timestamp is needed to stop.
        pytest.fail("consumed the future")

    got = blocks([turn(v)], streamed(), 100, 1450)
    assert [b["start_ms"] for b in got["s1"]] == [500]
    assert blocks([turn(v)], ordered([v, *frames(100, 1450)]), 0, 1449) == {}
    assert blocks([turn(v)], [], 0, 499) == {}
    assert blocks([], [], 500, 500) == {}
    with pytest.raises(ValueError):
        blocks([], [], 0, 500, step=0)


def test_medians_are_weighted_by_source_time_and_step_can_change():
    v = voice()
    rows = [
        v,
        *frames(0, 100, 100, 110, -40),
        *frames(100, 200, 100, 120, -30),
        *frames(200, 500, 300, 190, -16),
    ]
    value = blocks([turn(v)], ordered(rows), 0, 500)["s1"][0]
    assert value["values"] == {"pitch": 190.0, "energy": -16.0}
    assert value["valid_ms"] == 500
    rows = [v, *frames(0, 250, 50, 120, -30), *frames(250, 500, 50, 160, -10)]
    parts = blocks([turn(v)], ordered(rows), 0, 500, 250)["s1"]
    assert [b["values"]["pitch"] for b in parts] == [120, 160]
    assert blocks([turn(v)], ordered(rows), 0, 500)["s1"][0]["values"] == {"pitch": 140, "energy": -20}


@pytest.mark.parametrize("solo", [None, [], [[0, 349]], [[0, 200], [150, 400]], [[0, 501]]])
def test_no_solo_inference_from_turn_wide_metrics_or_speech(solo):
    v = voice()
    v["data"]["solo_ms"] = solo
    t = {**turn(v), "metrics": {"rate": {"personal": True, "value": 9}}}
    assert not blocks([t], ordered([v, *frames()]), 0, 500)


def test_only_complete_solo_frames_contribute_even_when_a_missing_sliver_would_change_the_vote():
    v = voice()
    v["data"]["solo_ms"] = [[1, 401]]
    out = blocks([turn(v)], ordered([v, *frames()]), 0, 500)["s1"][0]
    assert out["valid_ms"] == 350
    v["data"]["solo_ms"] = [[1, 399]]
    assert not blocks([turn(v)], ordered([v, *frames()]), 0, 500)
    v["data"]["solo_ms"] = [[0, 200], [300, 500]]
    rows = [v, *frames(0, 200, 50, 150), *frames(200, 300, 50, 999), *frames(300, 500, 50, 170)]
    item = blocks([turn(v)], ordered(rows), 0, 500)["s1"][0]
    assert item["values"]["pitch"] == 160 and item["valid_ms"] == 400


def test_pitch_and_energy_require_independent_coverage_and_real_vad():
    v = voice()
    rows = [v, *frames(0, 350), *frames(350, 500, pitch=None)]
    result = blocks([turn(v)], ordered(rows), 0, 500)["s1"][0]
    assert result["values"] == {"pitch": 150, "energy": -24} and result["valid_ms"] == 350
    for bad in [None, 0, -1, float("nan"), float("inf")]:
        rows = [v, *frames(0, 300), *frames(300, 500, pitch=bad)]
        result = blocks([turn(v)], ordered(rows), 0, 500)["s1"][0]
        assert result["values"] == {"energy": -24} and result["valid_ms"] == 500
    assert not blocks([turn(v)], ordered([v, *frames(speech=False)]), 0, 500)
    assert not blocks([turn(v)], ordered([v, *frames(0, 300), *frames(300, 500, speech=False)]), 0, 500)
    rows = [v, *frames(energy=float("nan"))]
    assert blocks([turn(v)], ordered(rows), 0, 500)["s1"][0]["values"] == {"pitch": 150}


def test_single_solo_span_must_supply_all_energy_for_preview():
    v = voice(0, 1000)
    v["data"]["solo_ms"] = [[0, 200], [300, 500], [550, 950]]
    rows = [v, *frames(0, 1000)]
    regular = blocks([turn(v)], ordered(rows), 0, 1000)["s1"]
    strict = blocks([turn(v)], ordered(rows), 0, 1000, track_solo=True)["s1"]
    assert strict[0] == regular[0] and "solo" not in strict[0]
    assert strict[1].pop("solo") == (550, 950, -24.0)
    assert regular == strict


def test_weak_overlap_is_not_mixed_into_single_solo_span():
    v = voice()
    v["data"]["solo_ms"] = [[0, 350], [400, 500]]
    rows = [
        v,
        *frames(0, 150, energy=-40),
        *frames(150, 350, energy=-10),
        *frames(400, 500, energy=-40),
    ]
    block = blocks([turn(v)], ordered(rows), 0, 500, track_solo=True)["s1"][0]
    assert block["values"]["energy"] == -40
    assert block["solo"] == (0, 350, -10.0)


def test_native_pitch_lookback_excludes_first_frame_after_another_voice():
    v = voice()
    v["data"]["solo_ms"] = [[128, 480]]
    rows = [v, *frames(0, 512, 32, source="prosody-1")]
    # 11 complete RMS frames, only 10 uncontaminated two-frame pitch estimates.
    item = blocks([turn(v)], ordered(rows), 0, 500)["s1"][0]
    assert item["values"] == {"energy": -24} and item["valid_ms"] == 352


def test_handoff_overlaps_and_unowned_interloper_veto_only_affected_cells():
    a, b = voice(0, 950), voice(950, 1500, "s2")
    result = blocks([turn(a), turn(b)], ordered([a, b, *frames(0, 1500)]), 0, 1500)
    assert {k: [p["start_ms"] for p in v] for k, v in result.items()} == {"s1": [0], "s2": [1000]}
    a, b = voice(0, 1500), voice(700, 750, None)
    for turns in ([turn(a)], [turn(a), turn(b)]):
        result = blocks(turns, ordered([a, b, *frames(0, 1500)]), 0, 1500)
        assert [p["start_ms"] for p in result["s1"]] == [0, 1000]
    assert not blocks([turn(voice(speaker=None))], ordered([voice(), *frames()]), 0, 500)


def test_no_join_by_time_alone_and_no_stale_or_unattributed_mix():
    v = voice()
    t = turn(v)
    for change in [
        {"event_id": "other"},
        {"rev": 2},
        {"end_ms": 499},
        {"track_id": "a2"},
        {"status": "ambiguous"},
        {"segment_id": 1},
        {"data": {**v["data"], "events": ["Music"]}},
    ]:
        assert not blocks([t], ordered([{**v, **change}, *frames()]), 0, 500)
    assert not blocks([{**t, "stale": True}], ordered([v, *frames()]), 0, 500)
    assert not blocks([t, {**t, "segment_id": 1}], ordered([v, *frames()]), 0, 500)
    other = [{**r, "segment_id": 1} for r in frames()]
    assert not blocks([t], ordered([v, *other]), 0, 500)


def test_mismatched_missing_or_duplicate_frames_cannot_inflate_support():
    v = voice()
    assert not blocks([turn(v)], ordered([v, *frames(), *frames()]), 0, 500)
    assert not blocks([turn(v)], ordered([v, *frames(0, 300), *frames(250, 500)]), 0, 500)
    for change in [{"status": "gap"}, {"track_id": "a2"}, {"end_ms": 500}]:
        rows = [{**r, **change} if r["topic"] == "audio.vad" else r for r in frames()]
        assert not blocks([turn(v)], ordered([v, *rows]), 0, 500)
    assert not blocks([turn(v)], ordered([v, *list(frames())[::2]]), 0, 500)


@pytest.mark.parametrize(
    ("module", "reason"),
    [
        ("audio", "audio_gap"),
        ("capture", "capture_gap"),
        ("monitor", "resume"),
        ("recorder", "recording_slow"),
        ("audio", "missing_samples"),
    ],
)
def test_discontinuity_vetoes_whole_straddling_turn_including_an_incomplete_final_cell(module, reason):
    v = voice(0, 1150)
    gap = {**event("system.quality", 1125, 1125, module=module), "status": "gap", "reason": reason}
    assert not blocks([turn(v)], ordered([v, *frames(0, 1150), gap]), 0, 1150)
    gap.update(start_ms=500, end_ms=500)
    first, second = voice(), voice(500, 1000, "s2")
    result = blocks(
        [turn(first), turn(second)], ordered([first, second, *frames(0, 1000), gap]), 0, 1000
    )
    assert set(result) == {"s1", "s2"}
    vision = {
        **event("system.quality", 300, 300, module="vision"),
        "status": "gap",
        "reason": "scene_cut",
    }
    assert blocks([turn(first)], ordered([first, *frames(), vision]), 0, 500)
