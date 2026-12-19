"""Known geometry samples test event boundaries, not recognition accuracy."""

import numpy as np
import pytest
from emotionscope.vision.models import Face
from emotionscope.vision.motion import Motion, RULES


def at(motion, t, kind="blink", value=0.0, quality=1.0):
    face = Face([0.15, 0.15, 0.68, 0.68], shape={"eyeBlinkLeft": 0.0}, pose={})
    for key in RULES[kind][0]:
        dest = face.pose if key.endswith("_deg") else face.shape
        dest[key] = value
    return motion.step(t, face, quality, np.zeros((5, 5), np.uint8), "f3")


@pytest.mark.parametrize(
    "kind,peak",
    [
        ("blink", 0.88),
        ("lip_press", 0.56),
        ("nod", 15.0),
        ("turn", 27.0),
        ("mouth_corner_raise", 0.73),
        ("mouth_corner_drop", 0.7),
        ("brow_raise", 0.64),
    ],
)
def test_known_onset_peak_reset(kind, peak):
    m = Motion(False)
    samples = [(0, 0), (50, 0), (100, 0), (150, peak * 0.81), (200, peak), (250, peak * 0.7), (300, 0)]
    actions = [r for t, v in samples for r in at(m, t, kind, v)]
    assert len(actions) == 1
    event = actions[0]
    assert event.data["kind"] == kind and event.track == "f3"
    assert (event.start, event.data["peak_ms"], event.end) == (100, 200, 300)
    assert event.data["evidence"] == list(RULES[kind][0])
    assert not event.data["baseline_ready"]


@pytest.mark.parametrize("reason", ["quality", "reset", "gap", "long", "too_short"])
def test_bad_measurement_and_gap_do_not_complete_action(reason):
    m = Motion(False)
    assert not at(m, 0)
    assert not at(m, 100)
    assert not at(m, 120, value=0.92)
    if reason == "quality":
        assert not at(m, 160, quality=0.01)
    if reason == "reset":
        m.reset()
    if reason == "long":
        for t in range(170, 980, 50):
            assert not at(m, t, value=0.93)
    assert not at(
        m,
        130 if reason == "too_short" else 1040 if reason == "long" else 520 if reason == "gap" else 230,
    )


def test_warmup_stays_with_one_short_term_track():
    m = Motion(False)
    for t in range(0, 31000, 100):
        assert not at(m, t)
    assert m.warm
    m.reset()
    assert not m.warm and not m.history
