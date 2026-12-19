"""Observable motion only. A new track never inherits the previous subject's baseline."""

from __future__ import annotations
from collections import deque
from dataclasses import dataclass
from statistics import median

import cv2
import numpy as np

from ..core.events import Draft

# feature keys, entry threshold, exit threshold, minimum duration, maximum duration
RULES = {
    "blink": (("eyeBlinkLeft", "eyeBlinkRight"), 0.43, 0.19, 45, 620),
    "brow_raise": (("browInnerUp", "browOuterUpLeft", "browOuterUpRight"), 0.24, 0.105, 90, 4800),
    "lip_press": (("mouthPressLeft", "mouthPressRight"), 0.24, 0.10, 80, 4500),
    "mouth_corner_raise": (("mouthSmileLeft", "mouthSmileRight"), 0.24, 0.10, 90, 8000),
    "mouth_corner_drop": (("mouthFrownLeft", "mouthFrownRight"), 0.20, 0.08, 90, 5500),
    "nod": (("pitch_deg",), 0.34, 0.13, 110, 1600),
    "turn": (("yaw_deg",), 0.37, 0.17, 130, 4500),
}
ANCHORS = [1, 6, 10, 33, 263, 152, 168, 234, 454, 197, 195, 5, 122, 351]
LOCALS = {
    "blink": [159, 145, 386, 374],
    "brow_raise": [70, 105, 107, 300, 334, 336],
    "lip_press": [13, 14, 82, 312],
    "mouth_corner_raise": [61, 291],
    "mouth_corner_drop": [61, 291],
}


class Flow:
    def __init__(self):
        self.prev = None

    def update(self, gray, mesh, box_width, q):
        if q < 0.57 or box_width < 95 or mesh is None or len(mesh) < 478:
            self.prev = None
            return {}
        h, w = gray.shape
        indices = ANCHORS + [i for sub in LOCALS.values() for i in sub]
        xy = np.ascontiguousarray(mesh[indices, :2] * np.array([w, h], dtype=np.float32))
        old = self.prev
        self.prev = (gray, xy)
        if old is None or old[0].shape != gray.shape:
            return {}
        frame, prev = old
        moved, valid, err = cv2.calcOpticalFlowPyrLK(
            frame,
            gray,
            prev,
            None,
            winSize=(15, 15),
            maxLevel=2,
            criteria=(cv2.TERM_CRITERIA_COUNT | cv2.TERM_CRITERIA_EPS, 18, 0.03),
        )
        if moved is None:
            return {}
        valid = (valid.ravel() != 0) & (err.ravel() < 22)
        n = len(ANCHORS)
        good = valid[:n]
        if np.sum(good) < 7:
            return {}
        # Subtract a robust similarity transform fitted to stable facial anchors.
        transform, _ = cv2.estimateAffinePartial2D(prev[:n][good], moved[:n][good], method=cv2.LMEDS)
        if transform is None:
            return {}
        residual = moved - cv2.transform(prev[:, None, :], transform).reshape(-1, 2)
        residual = np.linalg.norm(residual, axis=1) / box_width
        local = {}
        for name, idx in LOCALS.items():
            window = slice(n, n + len(idx))
            ok = valid[window]
            if ok.sum() >= 2:
                local[name] = round(float(np.median(residual[window][ok])), 5)
            n += len(idx)
        return local


@dataclass
class Candidate:
    start: int
    peak: int
    value: float
    quality: float
    flow: float
    frames: int = 1


class Motion:
    def __init__(self, enable_flow=True):
        self.history = deque(maxlen=2000)
        self.active = {}
        self.blocked = set()
        self.flow = Flow() if enable_flow else None
        self.last_ms = None
        self.baseline = {}
        self.refreshed = -1
        self.warm = False
        self.previous = {}
        self.recent = {}

    def reset(self):
        self.__init__(self.flow is not None)

    def step(self, t, face, quality, gray, track):
        if self.last_ms is not None and (t - self.last_ms > 360 or t <= self.last_ms):
            self.reset()
        self.last_ms = t
        if quality < 0.35:
            self.active.clear()
            return []
        output = []
        flow = (
            self.flow.update(gray, face.mesh, face.box[2] * gray.shape[1], quality) if self.flow else {}
        )
        feature = {**(face.shape or {}), **(face.pose or {})}
        values = {
            k: sum(feature.get(key, 0) for key in keys) / len(keys) for k, (keys, *_) in RULES.items()
        }
        while self.history and self.history[0][0] < t - 36000:
            self.history.popleft()
        if not self.history:
            self.baseline = values
            self.previous = values
        elif t - self.refreshed >= 500 and len(self.history) > 4:
            self.refreshed = t
            self.warm = t - self.history[0][0] >= 30000 and len(self.history) >= 90
            self.baseline = {k: median(row[k] for _, row in self.history) for k in RULES}
        for kind, (keys, enter, leave, minimum, maximum) in RULES.items():
            current = values[kind]
            geo = kind in {"turn", "nod"}
            base = self.baseline.get(kind, current)
            if geo:
                score = abs(current - base) / (32 if kind == "turn" else 24)
            else:
                score = max(0, current - min(0.32, base)) if kind == "blink" else max(0, current - base)
            local = flow.get(kind, 0.0)
            if score < leave:
                self.blocked.discard(kind)
            if kind not in self.active:
                if (
                    score >= enter
                    and kind not in self.blocked
                    and t - self.recent.get(kind, -500) > 110
                    and self.history
                ):
                    self.active[kind] = Candidate(self.history[-1][0], t, score, quality, local)
                continue
            state = self.active[kind]
            if score > state.value:
                state.peak = t
                state.value = score
            state.flow = max(state.flow, local)
            state.quality = min(state.quality, quality)
            state.frames += 1
            length = t - state.start
            if score >= leave and length < maximum:
                continue
            self.active.pop(kind)
            if length >= maximum:
                self.blocked.add(kind)
                continue
            if (
                not minimum <= length < maximum
                or state.peak >= t
                or (kind == "blink" and state.frames < 2)
            ):
                continue
            self.recent[kind] = t
            evidence = list(keys)
            if state.flow > 0.003:
                evidence.append("stabilized_lk")
            data = dict(
                kind=kind,
                peak_ms=state.peak,
                strength=round(min(1, state.value), 5),
                evidence=evidence,
                baseline_ready=self.warm,
                flow_relative=state.flow if self.flow else None,
            )
            output.append(Draft("face.action", state.start, data, t, track, "motion-1", state.quality))
        if quality >= 0.5 or not self.history:
            self.history.append((t, values))
        self.previous = values
        return output
