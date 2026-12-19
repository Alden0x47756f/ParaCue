"""Speaker grouping tests with deterministic embeddings, no model or audio device required."""

from types import SimpleNamespace

import numpy as np
import pytest

from emotionscope.audio import pipeline, speakers
from emotionscope.audio.models import Recognizer
from emotionscope.audio.speakers import Speakers, unit
from emotionscope.contracts import Query, SessionRequest
from emotionscope.core.jobs import Job, Runner
from emotionscope.sources.file import Sample
from emotionscope.storage.store import Store


def signature(pcm):
    return [np.count_nonzero(pcm > 0), np.count_nonzero(pcm < 0)]


def test_short_and_ambiguous_clips_do_not_create_or_move_profiles():
    group = Speakers(signature)
    a, b = np.eye(2)
    assert group.identify(a, 20) is None
    assert group.identify(unit([0, 0]), 60) is None
    assert group.identify(unit([np.nan, 1]), 60) is None
    assert group.identify(a, 60) == "s1"
    assert group.identify(b, 60) == "s2"
    assert group.identify(b, 20) == "s2"
    assert group.identify(unit([1.0, 0.98]), 65) is None
    assert group.durations == [60, 60]
    assert Speakers(signature).identify(b, 60) == "s1"


def test_split_contiguous_voices_keeps_utterance_context_and_offsets():
    # Two switches without a VAD pause, with five frames of ASR padding at either end.
    frames = [0] * 5 + [1] * 60 + [-1] * 60 + [1] * 60 + [0] * 5
    rows = [(32 * i, 32 * (i + 1), np.full(512, v, np.float32)) for i, v in enumerate(frames)]
    turns = Speakers(signature).turns(rows, 5 * 32, 185 * 32)
    assert [(begin, end, speaker) for _, begin, end, speaker in turns] == [
        (5 * 32, 65 * 32, "s1"),
        (65 * 32, 125 * 32, "s2"),
        (125 * 32, 185 * 32, "s1"),
    ]
    assert [row[0] for turn, *_ in turns for row in turn] == [row[0] for row in rows]


def test_segmentation_projects_model_frames_to_vad_centers(monkeypatch):
    def run(_, data):
        assert data["x"].shape == (1, 1, 4 * 512)
        return [np.eye(7)[None]]

    model = SimpleNamespace(
        run=run,
        get_modelmeta=lambda: SimpleNamespace(
            custom_metadata_map={"receptive_field_size": "991", "receptive_field_shift": "270"}
        ),
    )
    monkeypatch.setattr("emotionscope.audio.models.load_cpu_session", lambda registry, name: model)
    labels = speakers.load_segmentation(None)(np.zeros((4, 512), np.float32))
    assert labels.tolist() == [0, 1, 3, 5]


def test_solo_voice_only_updates_centers_and_local_labels_can_swap():
    labels = np.array([1] * 48 + [4] * 10 + [2] * 48)
    values = [1] * 48 + [3] * 10 + [-1] * 48
    rows = [(32 * i, 32 * (i + 1), np.full(512, v, np.float32)) for i, v in enumerate(values)]

    def extract(pcm):
        assert not np.any(pcm == 3)
        return signature(pcm)

    group = Speakers(extract, lambda _: labels)
    first = group.turns(rows, 0, rows[-1][1])
    assert group.solo == {first[0][1]: [[0, 48 * 32]], first[1][1]: [[58 * 32, 106 * 32]]}
    assert group.durations == [48, 48]
    assert [speaker for *_, speaker in first] == ["s1", "s2"]
    assert [row[0] for turn, *_ in first for row in turn] == [row[0] for row in rows]
    labels = labels[::-1]
    assert [speaker for *_, speaker in group.turns(rows, 0, rows[-1][1])] == ["s1", "s2"]
    labels = np.full(len(rows), 6)
    assert group.turns(rows, 0, rows[-1][1]) == [(rows, 0, rows[-1][1], None)]
    assert group.durations == [96, 96]
    assert group.solo == {0: []}


def test_check_same_local_label_after_pause_and_merge_unresolved_replies():
    labels = np.array([1] * 24 + [0] * 8 + [1] * 24)
    assert speakers.speaker_changes(labels) == [28]
    assert speakers.speaker_changes(np.array([1] * 25 + [2] * 4 + [1] * 25)) == []
    rows = [(32 * i, 32 * (i + 1), np.full(512, v, np.float32)) for i, v in enumerate(labels)]
    group = Speakers(signature, lambda _: labels)
    assert group.turns(rows, 0, rows[-1][1]) == [(rows, 0, rows[-1][1], None)]
    assert group.solo == {0: [[0, 24 * 32], [32 * 32, 56 * 32]]}
    assert group.last_id == 0


def test_uncertain_voice_needs_repetition_and_mixed_replies_never_enroll():
    group = Speakers(signature)
    a, b, c = np.eye(3)
    assert group.identify(a, 60) == "s1"
    assert group.identify(c, 48, mixed=True) is None
    assert group.identify(a, 48, mixed=True) == "s1"
    assert group.durations == [60]
    similar = unit(0.4 * a + b)
    assert group.identify(similar, 48) is None
    assert group.identify(similar, 48, mixed=True) is None
    assert group.last_id == 1
    assert group.identify(similar, 48) == "s2"
    assert group.durations == [60, 96]


def fake_predictions(clips):
    return [
        Recognizer.result(
            SimpleNamespace(
                text="A" if np.sum(clip) > 0 else "B",
                lang="en",
                emotion="<|EMO_UNKNOWN|>",
                event="<|Speech|>",
                tokens=[],
                timestamps=[],
            )
        )
        for clip in clips
    ]


@pytest.fixture
def setup(monkeypatch):
    speech = SimpleNamespace(device="cpu", many=fake_predictions)
    pool = SimpleNamespace(vad=object(), speech=speech, registry=None)
    monkeypatch.setattr(pipeline, "VAD", lambda _: lambda frame: float(np.any(frame)))
    req = SessionRequest(
        mode="batch",
        backend="cpu",
        channels=["audio"],
        modules=["audio.expression", "speech.text"],
        source={"kind": "asset", "asset_id": "test"},
    )
    return pool, req


def feed(audio, frames):
    pcm = np.repeat(np.asarray(frames, np.float32), 512)
    return audio.step(Sample("audio", 0, pcm)) + audio.finish()


def test_bad_segmenter_falls_back_without_interrupting_captions(setup):
    def unavailable(_):
        raise RuntimeError("bad output")

    group = Speakers(signature, unavailable)
    audio = pipeline.Audio(*setup, speakers=group)
    rows = feed(audio, [1] * 60 + [-1] * 60)
    assert group.segment is None
    assert audio.runtime["pyannote"]["reason"] == "speaker_failed"
    assert [(r.data["text"], r.data["speaker_id"]) for r in rows if r.topic == "speech.text"] == [
        ("A", "s1"),
        ("B", "s2"),
    ]


def test_nonspeech_event_is_kept_without_speaker_assignment(setup):
    audio = pipeline.Audio(*setup, speakers=Speakers(signature))
    pred = fake_predictions([np.ones(512)])[0]
    pred["events"] = ["Laughter"]
    rows = audio._result(pred, True, 0, 1200, 0, "s1")
    assert rows[-1].data["events"] == ["Laughter"]
    assert all("speaker_id" not in row.data for row in rows)
    pred["events"].append("Speech")
    assert all(row.data["speaker_id"] == "s1" for row in audio._result(pred, True, 0, 1200, 0, "s1"))


def test_batch_order_and_seek_keep_same_ids_without_embedding_data(setup):
    speakers = Speakers(signature)
    audio = pipeline.Audio(*setup, speakers=speakers)
    audio.limit = 4
    rows = feed(audio, [1] * 36 + [0] * 20 + [-1] * 48)
    assert [(r.topic, r.data["speaker_id"]) for r in rows] == [
        ("speech.text", "s1"),
        ("audio.expression", "s1"),
        ("speech.text", "s2"),
        ("audio.expression", "s2"),
    ]
    assert [r.data["text"] for r in rows if r.topic == "speech.text"] == ["A", "B"]
    assert rows[1].data["label"] == "unknown"
    for i, row in enumerate(rows, 1):
        assert row.event("test", 0, i).track_id == "a1"
    seek = pipeline.Audio(*setup, speakers=speakers)
    assert feed(seek, [-1] * 20)[0].data["speaker_id"] == "s2"


@pytest.mark.parametrize("fail_init", [True, False])
def test_missing_or_faulty_model_does_not_break_transcription(setup, monkeypatch, fail_init):
    def fail(_):
        raise RuntimeError("simulated bad model")

    monkeypatch.setattr(pipeline, "load_speakers", fail if fail_init else lambda _: Speakers(fail))
    audio = pipeline.Audio(*setup)
    rows = feed(audio, [1] * 48)
    assert [row.topic for row in rows] == ["system.quality", "speech.text", "audio.expression"]
    assert rows[0].data["module"] == "campplus"
    assert rows[1].data["text"] == "A" and "speaker_id" not in rows[1].data
    assert rows[2].reason == "no_voice_label"
    assert audio.speakers is None


@pytest.mark.parametrize("checkpoint", [0, 1500])
def test_process_restart_never_reuses_a_previous_speaker_number(
    setup, monkeypatch, tmp_path, checkpoint
):
    pool, req = setup
    monkeypatch.setattr(pipeline, "load_speakers", lambda _, **kwargs: Speakers(signature))
    store = Store(tmp_path)
    try:
        store.create({"id": "test", "created_ms": 0, "request": req.model_dump()})
        runner = Runner(SimpleNamespace(store=store, pool=pool), Job("test", req))
        runner.init_processors(0, False)
        runner.emit(feed(runner.a, [1] * 48 + [0] * 20 + [-1] * 48))
        runner.flush(True)
        # The first voice has a custom label, the second one has no saved name.
        store.rename_speaker("test", "s1", "Alice")
        assert store.session("test")["speaker_last_id"] == 2
    finally:
        store.close()

    store = Store(tmp_path)
    try:
        job = Job("test", req, start=checkpoint, checkpoint=checkpoint)
        restored = Runner(SimpleNamespace(store=store, pool=pool), job)
        restored.init_processors(checkpoint, False)
        # Replaying warmup must not overwrite stored events or relabel new ones.
        restored.emit(feed(restored.a, [1] * 48 + [0] * 20 + [-1] * 48 + [0] * 20 + [-1] * 48))
        restored.flush(True)
        events = store.events("test", Query(topics=["audio.expression"]))["data"]
        assert [item["data"]["speaker_id"] for item in events] == ["s1", "s2", "s4"]
        captions = store.events("test", Query(topics=["speech.text"]))["data"]
        assert [item["data"]["speaker_id"] for item in captions] == ["s1", "s2", "s4"]
        assert store.session("test")["speaker_names"] == {"s1": "Alice"}
        assert store.session("test")["speaker_last_id"] == 4
    finally:
        store.close()
