"""Synthetic checks for statement review. No model, service or saved session needed."""

import json

import pytest

from emotionscope import research
from emotionscope.analysis.review_signals import enrich
from emotionscope.contracts import ServiceError


def parse(finding, *, records=None, **optional):
    raw = {"finding": finding, **optional}
    data = {"records": {"A": {"text": "举例"}, **(records or {})}}
    return research.parse_research(json.dumps(raw, ensure_ascii=False), data)


def test_full_report_preserves_independent_scores_and_long_reading_without_fixed_labels():
    finding = {
        "headline": "他在避谈决定的时间",
        "reason": "我怀疑他在故意误导。" + "他说的是签字，不是做出决定。" * 50,
        "reading": "没有绑定声画，仍可根据他的用词形成判断。",
        "scores": {"deception": 85.5, "stress": 0, "smile": 100, "gaze": 12},
        "scan": {
            "deception": "有明确动机，前后说法也不一致。",
            "body": "主体没有挪动。",
            "voice": "停顿增加。",
            "micro": "抬眉后回落。",
            "stress": "措辞平静。",
            "smile": "笑容自然。",
            "gaze": "视线移开。",
        },
    }
    checks = [{"question": "何时决定？"}, {"question": "何时签字？", "refs": ["E1"]}]
    report = parse(
        {**finding, "priority": "high"},
        checks=checks,
        signals={"decision": "ignore"},
        records={"E1": {"text": "会议纪要"}},
    )
    assert report["finding"] == {**finding, "evidence": []}
    assert [c["question"] for c in report["checks"]] == [c["question"] for c in checks]
    assert report["checks"][1]["refs"] == ["E1"]


def test_scores_are_not_defaults_or_generated_from_labels_and_refs_are_checked():
    raw = {"reason": "可能隐瞒。", "kind": "conflict", "scores": {"deception": None}}
    assert "scores" not in parse(raw)["finding"]
    raw["refs"] = ["C1", "C1", "E1"]
    records = {"C1": {"text": "旧话", "corrected": "新话"}, "E1": {"text": "材料"}}
    assert parse(raw, records=records)["finding"]["evidence"] == [
        {"ref": "C1", "quote": "新话"},
        {"ref": "E1", "quote": "材料"},
    ]
    with pytest.raises(ServiceError) as exc:
        parse(raw)
    assert exc.value.error["code"] == "FORMAT"


@pytest.mark.parametrize("bad", [-0.01, 101, True, float("nan"), float("inf"), "80%"])
def test_invalid_numeric_scores_are_not_reported(bad):
    with pytest.raises(ServiceError) as exc:
        parse({"reason": "判断", "scores": {"deception": bad}})
    assert exc.value.error["code"] == "FORMAT"


def test_heart_measurement_comes_from_independent_record_only():
    raw = {"reason": "判断", "scan": {"heart_ref": "E1", "heart": "120 bpm"}}
    assert "scan" not in parse(raw)["finding"]
    assert "scan" not in parse(raw, records={"E1": {"text": "音乐 85 bpm"}})["finding"]
    evidence = {"E1": {"source": "心率带记录", "text": "回答时 85 次/分"}}
    assert parse(raw, records=evidence)["finding"]["scan"] == {"heart": "85 次/分（E1）"}


def event(topic, ms, data, track="f1", **attrs):
    return {
        "start_ms": ms,
        "end_ms": ms + 1,
        "topic": topic,
        "data": data,
        "track_id": track,
        "status": "ok",
        **attrs,
    }


def test_review_voice_omits_mixed_frames_and_works_without_spectral_measurements():
    words = {
        "A": {"speaker": "s1", "from_ms": 0, "to_ms": 1000},
        "C1": {"speaker": "s2", "from_ms": 600, "to_ms": 1000},
    }
    rows = [
        event("audio.prosody", ms, {"f0_hz": 140, "rms_dbfs": -20, "spectral_ratio_db": -7}, "a1")
        for ms in range(0, 600, 100)
    ]
    rows.extend(event("audio.prosody", ms, {"f0_hz": 999}, "a1") for ms in range(600, 960, 40))
    windows = {"during": {"from_ms": 0, "to_ms": 1000}}
    enrich(windows, rows, None, words)
    assert windows["during"]["voice"] == {
        "speaker": "s1",
        "samples": 6,
        "f0_hz": 140,
        "rms_dbfs": -20,
        "spectral_ratio_db": -7,
    }
    rows[0]["data"].pop("spectral_ratio_db")
    enrich(windows, rows, None, words)
    assert "spectral_ratio_db" not in windows["during"]["voice"]


def test_review_facial_stats_use_simultaneous_aus_and_stable_eyes_for_selected_person():
    rows = []
    for t in range(0, 800, 100):
        units = {"AU04": 0.3, "AU06": float(t >= 300), "AU12": float(t <= 400)}
        pose = {"pitch_deg": 1, "yaw_deg": 2, "roll_deg": 0}
        eyes = {
            "eye" + name + side: 0
            for name in ("Blink", "LookIn", "LookOut", "LookUp", "LookDown")
            for side in ("Left", "Right")
        }
        eyes["eyeBlinkRight"] = float(t == 200)
        rows.extend(
            [
                event("face.au", t, {"scale": "probability", "values": units}),
                event("face.pose", t, pose),
                event("face.shape", t, {"weights": eyes}),
                event("face.au", t, {"scale": "probability", "values": {"AU04": 1}}, "f2"),
            ]
        )
    window = {"from_ms": 0, "to_ms": 900}
    enrich({"during": window}, rows, "f1", {"A": {}})
    assert window["gaze"]["samples"] == 7
    assert window["tension_au"] == {"AU04": 0.3}
    assert (window["smile"]["au12_on"], window["smile"]["both_on"]) == (5, 2)
    assert "weights" not in str(window)
    rows.append(event("face.box", 420, {}, reason="face_lost", status="unavailable"))
    recovered = {"from_ms": 0, "to_ms": 900}
    enrich({"during": recovered}, rows, "f1", {"A": {}})
    assert recovered["smile"] == window["smile"]
    missing = {"from_ms": 0, "to_ms": 900}
    long_gap = [r for r in rows if r["start_ms"] not in (300, 400, 500)]
    enrich({"during": missing}, long_gap, "f1", {"A": {}})
    assert "smile" not in missing
    rows.append(event("system.quality", 400, {}, None, reason="scene_cut", status="gap"))
    window = {"from_ms": 0, "to_ms": 900}
    enrich({"during": window}, rows, "f1", {"A": {}})
    assert "gaze" not in window and "smile" not in window
