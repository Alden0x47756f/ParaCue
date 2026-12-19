"""Turn detection and session-local speaker clustering. Embeddings never leave memory."""

from __future__ import annotations

from collections import deque

import numpy as np

from .models import OnnxModel, cuda_reason, preload_runtime


def load_speakers(registry, *, embed_gpu=False, segment_gpu=False):
    path = registry.get("campplus.zh_en.onnx")
    preload_runtime()
    import sherpa_onnx

    info = {"backend": "cpu", "version": "zh-en/16k"}
    runtime = {"campplus": info}

    def build(device):
        return sherpa_onnx.SpeakerEmbeddingExtractor(
            sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(path), num_threads=3, provider=device)
        )

    model = None
    if embed_gpu:
        reason = cuda_reason(512)
        if not reason:
            try:
                model = build("cuda")
                info.update(backend="cuda")
            except Exception:
                reason = "cuda_init_failed"
        if reason:
            info.update(reason=reason)
    if model is None:
        model = build("cpu")

    def compute(pcm):
        stream = model.create_stream()
        stream.accept_waveform(16000, pcm)
        stream.input_finished()
        if not model.is_ready(stream):
            return None
        return model.compute(stream)

    def extract(pcm):
        nonlocal model
        try:
            return compute(pcm)
        except Exception:
            if info["backend"] != "cuda":
                raise
        model = build("cpu")
        info.update(backend="cpu", reason="cuda_failed")
        return compute(pcm)

    try:
        segment = load_segmentation(registry, segment_gpu)
        runtime["pyannote"] = segment.info
    except Exception:  # noqa: BLE001 - ONNX Runtime providers raise different native errors
        # The original CAM++ detector also works with an older model directory.
        segment = None
    speakers = Speakers(extract, segment)
    speakers.runtime = runtime
    return speakers


def load_segmentation(registry, gpu=False):
    model = OnnxModel(registry, "pyannote.segmentation.onnx", "3.0/fp32", gpu)
    meta = model.model.get_modelmeta().custom_metadata_map
    center = int(meta["receptive_field_size"]) // 2
    shift = int(meta["receptive_field_shift"])

    def segment(frames):
        logits = model.run(None, {"x": frames.reshape(1, 1, -1)})[0][0]
        # Sample the closest output to each 32 ms VAD frame's midpoint.
        index = (np.arange(len(frames)) * 512 + 256 - center + shift // 2) // shift
        return logits.argmax(axis=1)[index.clip(0, len(logits) - 1)]

    segment.info = model.info
    return segment


def speaker_changes(labels):
    # Pyannote powerset labels are local to this call. 0 is silence, 1..3
    # are solo voices, 4..6 are overlapping pairs. Ignore brief label flicker.
    solo = np.flatnonzero((labels >= 1) & (labels <= 3))
    # Also check either side of 256+ ms of silence or overlap. Similar
    # voices on one microphone can receive the same local label.
    boundaries = (np.diff(labels[solo]) != 0) | (np.diff(solo) > 8)
    groups = np.split(solo, np.flatnonzero(boundaries) + 1)
    cuts = []
    previous = None
    for group in groups:
        if len(group) < 12:
            continue
        if previous is not None:
            a, b = previous[-1], group[0]
            if (
                labels[a] != labels[b]
                or (b - a > 8 and min(len(previous), len(group)) >= 16)
                or b - a > 20
            ):
                cuts.append(int(a + b + 1) // 2)
        previous = group
    return cuts


def unit(vector):
    if vector is None:
        return None
    vector = np.asarray(vector, dtype=np.float32)
    norm = np.linalg.norm(vector)
    return vector / norm if np.isfinite(norm) and norm > 1e-6 else None


class Speakers:
    # One frame is 512 samples / 32 ms. Try adjacent 1.44 s windows every 480 ms.
    WINDOW = 45
    HOP = 15
    MAX_SPEAKERS = 32

    def __init__(self, extract, segment=None):
        self.runtime = {"campplus": {"backend": "cpu", "version": "zh-en/16k"}}
        if segment is not None:
            self.runtime["pyannote"] = {"backend": "cpu", "version": "3.0/fp32"}
        self.extract = extract
        self.segment = segment
        self.offset = 0
        self.centers = []
        self.durations = []
        self.uncertain = deque(maxlen=8)

    @property
    def last_id(self):
        return self.offset + len(self.centers)

    def identify(self, vector, frames, *, mixed=False):
        if vector is None or frames < 14:
            return None
        can_add = (
            not mixed
            and frames >= 32
            and len(self.centers) < self.MAX_SPEAKERS
            and self.last_id < 999_999
        )
        if self.centers:
            scores = np.array(self.centers) @ vector
            i = int(scores.argmax())
            best = scores[i]
            # Longer samples retain more speaker detail. Tighten the match when
            # both sides have at least two seconds of audio, to distinguish
            # similar timbres. Avoid creating new IDs inside the uncertain band.
            reliable = min(frames, self.durations[i]) >= 64
            margin = best - np.partition(scores, -2)[-2] if len(scores) > 1 else 1
            if mixed:
                # Short replies bordering crosstalk may only match a known
                # voice with strong evidence, never create or update a profile.
                clear = best >= 0.60 and margin >= 0.10
                distinct = len(scores) > 1 and best >= 0.45 and margin >= 0.30
                return f"s{self.offset + i + 1}" if clear or distinct else None
            # A previously ambiguous voice can earn a new ID on repetition.
            # Do not rewrite labels already shown to the user.
            if can_add and best < 0.50 and self.uncertain:
                matches = np.array([v for v, _ in self.uncertain]) @ vector
                j = int(matches.argmax())
                if matches[j] >= max(0.56, best + 0.10):
                    prior, count = self.uncertain[j]
                    del self.uncertain[j]
                    self.centers.append(unit(prior * count + vector * frames))
                    self.durations.append(count + frames)
                    return f"s{self.last_id}"
            threshold = 0.50 if reliable else 0.42
            if frames < 32 and self.durations[i] >= 128 and margin > 0.20:
                threshold = 0.40
            if best >= threshold:
                # A short or mixed utterance must not shift a reliable prototype.
                if margin < (0.05 if reliable else 0.10):
                    return None
                if frames >= 32 and best >= 0.56:
                    self.centers[i] = unit(self.centers[i] * self.durations[i] + vector * frames)
                    self.durations[i] = min(1024, self.durations[i] + frames)
                return f"s{self.offset + i + 1}"
            if best > (0.38 if reliable else 0.28):
                if can_add:
                    self.uncertain.append((vector, frames))
                return None
        if not can_add:
            return None
        self.centers.append(vector)
        self.durations.append(frames)
        return f"s{self.last_id}"

    def _changes(self, frames):
        """Find strong voice changes within one VAD interval, without chopping every pause."""
        w = self.WINDOW
        if len(frames) < 2 * w:
            return []
        vectors = {}

        def window(at):
            if at not in vectors:
                vectors[at] = unit(self.extract(frames[at : at + w].ravel()))
            return vectors[at]

        candidates = []
        for i in sorted({*range(w, len(frames) - w, self.HOP), len(frames) - w}):
            a, b = window(i - w), window(i)
            if a is not None and b is not None and (similarity := a @ b) < 0.40:
                candidates.append((similarity, i))

        # Align a low-similarity point with the nearest quiet syllable boundary.
        # Suppress adjacent candidates for the same change of voice.
        cuts = []
        for _, i in sorted(candidates):
            if any(abs(i - cut) < w for cut in cuts):
                continue
            lo, hi = i - 12, i + 12
            power = np.mean(np.square(frames[lo - 1 : hi + 1]), axis=1)
            energy = np.convolve(power, [1, 1], mode="valid")
            penalty = np.square(np.linspace(-1, 1, len(energy))) * np.mean(energy) * 0.10
            cuts.append(lo + int(np.argmin(energy + penalty)))
        return sorted(cuts)

    def _partition(self, frames):
        if self.segment is not None and len(frames) >= 14:
            try:
                labels = self.segment(frames)
            except Exception:  # noqa: BLE001 - isolate errors from the optional ONNX model
                # Inference failures must not disable the embedding extractor or captions.
                self.segment = None
            else:
                return speaker_changes(labels), labels
        return self._changes(frames), None

    def turns(self, records, begin, end):
        # The ASR needs its original leading and trailing context. Exclude that
        # context from speaker comparisons, which are sensitive to silence.
        start = next(i for i, row in enumerate(records) if row[0] >= begin)
        stop = next((i for i, row in enumerate(records) if row[0] >= end), len(records))
        frames = np.stack([row[2] for row in records[start:stop]])
        cuts, labels = self._partition(frames)
        # Keep the exact solo spans used for this voice. A mixed interval can still
        # have a valid transcript without being a valid sample of that person's pitch.
        self.solo = {}
        turns = []
        left = 0
        previous_label = None
        for right in [*cuts, len(frames)]:
            clean = frames[left:right]
            mixed = False
            label = None
            if labels is not None:
                # Only solo speech contributes to the embedding. Leave the
                # original signal intact for captions, including overlapping speech.
                local = labels[left:right]
                label = np.bincount(local, minlength=7)[1:4].argmax() + 1
                clean = clean[local == label]
                overlap = np.count_nonzero(local >= 4)
                mixed = overlap >= 4 and (len(clean) < self.WINDOW or 4 * overlap >= len(local))
            pcm = clean.ravel()
            audible = len(clean) >= max(14, (right - left) / 2) and np.mean(pcm * pcm) > 1e-8
            vector = unit(self.extract(pcm)) if audible else None
            speaker = self.identify(vector, len(clean), mixed=mixed)
            first = start + left if left else 0
            last = start + right if right < len(frames) else len(records)
            t = records[first][0] if first else begin
            until = records[last][0] if last < len(records) else end
            # Keep a continuous unassigned utterance together when a pause
            # prompted a second check but neither side had a confident match.
            same_local = label is not None and label == previous_label
            spans = []
            if label is not None:
                for i in np.flatnonzero(local == label):
                    a, b, _ = records[start + left + i]
                    a, b = max(a, t), min(b, until)
                    if a >= b:
                        continue
                    if spans and spans[-1][1] == a:
                        spans[-1][1] = b
                    else:
                        spans.append([a, b])
            if turns and turns[-1][3] == speaker and (speaker or same_local):
                # A transient change in pitch or noise needn't split a sentence.
                earlier, t, _, _ = turns.pop()
                spans = self.solo.get(t, []) + spans
                earlier.extend(records[first:last])
                turns.append((earlier, t, until, speaker))
            else:
                turns.append((records[first:last], t, until, speaker))
            if labels is not None:
                self.solo[t] = spans
            previous_label = label
            left = right
        return turns
