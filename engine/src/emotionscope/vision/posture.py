"""Causal hand-to-face events. Never share history between people or segments."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import cv2
import numpy as np

from ..contracts import ServiceError
from ..core.events import Draft
from .body import Body, Hold
from .posture_hands import CropMotion, Observation, Scene
from .posture_model import HISTORY, MODEL, predict

FILTER_ERRORS = (ServiceError, OSError, RuntimeError, ValueError, cv2.error)


@dataclass(slots=True)
class Cue:
    t: int
    kind: str | None
    strong: bool
    anchor: np.ndarray | None
    deep: bool

    @classmethod
    def make(cls, t, obs, score):
        anchor = None
        deep = False
        if obs.hand is not None:
            pts = obs.hand[1:, :2]
            radial = (((pts - [0.5, 0.53]) / [0.52, 0.56]) ** 2).sum(1)
            order = np.argsort(radial)
            anchor = pts[order[:3]].mean(0)
            deep = radial[order[1]] < 0.83 and -0.08 < anchor[1] < 1.07
        return cls(t, obs.kind, score >= 0.4, anchor, deep)


class Contact:
    """Confirm once, then extend the original event even when fingers change position."""

    def __init__(self):
        self.window = deque(maxlen=3)
        self.clear()

    def clear(self):
        self.window.clear()
        self.active = None
        self.misses = 0

    def step(self, cue):
        if self.window and not 0 < cue.t - self.window[-1].t <= 540:
            self.clear()
        if not cue.strong and not (cue.kind and cue.anchor is not None):
            self.misses += 1
            if self.misses > 1:
                self.clear()
            return None
        self.misses = 0
        self.window.append(cue)
        if self.active is None:
            q = self.window
            if len(q) < 3 or cue.t - q[0].t > 800:
                return None
            score = sum(v.strong for v in q) >= 2 and sum(v.anchor is not None for v in q) >= 2
            stable = (
                all(v.kind and v.anchor is not None for v in q)
                and sum(v.deep for v in q) >= 2
                and all(np.linalg.norm(v.anchor - cue.anchor) <= 0.19 for v in q)
            )
            if not (score or stable):
                return None
            site = next((v.kind for v in q if v.kind), "hand_near_face")
            self.active = Hold(site, q[0].t, cue.t, 3)
        else:
            self.active.last = cue.t
            self.active.count += 1
        return self.active


class Track:
    def __init__(self):
        self.motion = CropMotion()
        self.history = deque(maxlen=HISTORY)
        self.contact = Contact()
        self.reset()

    def reset(self):
        self.history.clear()
        self.contact.clear()
        self.last_hand = None
        self.next_scan = self.blocked_until = -1

    def observe(self, ms, obs, weights):
        self.history.append(obs.row)
        if obs.hand is not None:
            self.last_hand = ms
            self.motion.until = ms + 760
        active = obs.hand is not None or (
            obs.wrist and self.last_hand is not None and ms - self.last_hand <= 510
        )
        return Cue.make(ms, obs, predict(self.history, weights) if active else 0.0)


class TemporalBody(Body):
    def __init__(self, detector, begin, weights, objects=None, *, motion=False):
        super().__init__(detector, begin, motion=motion)
        self.weights = weights
        self.objects = objects
        self.tracks = {}
        self.last_tick = None

    def forget(self, track):
        super().forget(track)
        self.tracks.pop(track, None)

    def _blocked(self, state, cue, scene, box, hand):
        if self.objects is None:
            return False
        if (cue.kind or cue.strong) and hand is not None and cue.t >= state.next_scan:
            state.next_scan = cue.t + 450
            try:
                if self.objects.held(scene.raw, box, hand):
                    state.blocked_until = cue.t + 740
            except FILTER_ERRORS:
                # A broken optional object detector must not suppress the rest of the session.
                self.objects = None
                return False
        return cue.t <= state.blocked_until

    def step(self, ms, rgb, boxes, reset=False, frames=()):
        if self.arm_motion:
            self.arm_motion.retain(boxes, reset or ms * 1000 <= self.grid.last)
        if reset or not boxes:
            self.tracks.clear()
            self.holds.clear()
        else:
            for key in self.tracks.keys() - boxes.keys():
                self.forget(key)
        if not boxes or not self.grid.due(ms * 1000):
            return []
        if self.last_tick is not None and not 0 < ms - self.last_tick <= 450:
            self.tracks.clear()
            self.holds.clear()
        self.last_tick = ms
        scene = Scene(self.detector, rgb, boxes)
        rows = []
        folded = {}
        for frame in frames:
            track = frame.track
            if track not in boxes:
                continue
            if track not in self.tracks:
                self.tracks[track] = Track()
            state = self.tracks[track]
            allow = not scene.single or state.motion.need(ms, rgb, boxes[track])
            obs = scene.observe(frame, allow)
            if not isinstance(obs, Observation):
                state.reset()
                if obs == "arms_folded":
                    folded[track] = obs
                continue
            cue = state.observe(ms, obs, self.weights)
            if self._blocked(state, cue, scene, boxes[track], obs.hand):
                state.contact.clear()
                continue
            event = state.contact.step(cue)
            if event is not None:
                rows.append(
                    Draft(
                        "body.action",
                        event.start,
                        {"kind": event.kind, "samples": event.count},
                        end=event.last + 1,
                        track=track,
                        source=MODEL + ("-filtered" if self.objects else ""),
                        rev=event.count - 2,
                    )
                )
        rows.extend(self.confirm(ms, folded))
        if self.arm_motion:
            h, w = scene.rgb.shape[:2]
            rows.extend(self.arm_motion.measure(ms, scene.poses, scene.owners, boxes, w, h))
        return rows
