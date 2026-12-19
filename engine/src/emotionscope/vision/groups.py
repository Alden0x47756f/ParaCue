"""Conservative face grouping within one analysis only. No biometric templates on disk."""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from ..contracts import ServiceError
from . import focus
from .identity import People, SecondLook
from .models import iou
from .motion import Motion


@dataclass(slots=True)
class Visible:
    box: list
    patch: np.ndarray | None
    seen: int
    checked: int
    motion: Motion
    recent: np.ndarray | None


class FaceGroups:
    MAX_VISIBLE = 4
    MAX_ANCHORS = 64

    def __init__(self, pool, flow):
        self.flow = flow
        self.active = {}
        self.anchors = {}
        self.people = People()
        self.alignment = SecondLook(pool)
        self.last_id = 0
        self.model = None
        try:
            self.model = focus.SFace(pool)
            self.info = getattr(self.model, "info", {"backend": "cpu", "version": "2021dec/int8"})
        except (ServiceError, cv2.error, OSError, KeyError, RuntimeError):
            self.info = {"backend": "cpu", "version": "2021dec/int8", "reason": "sface_unavailable"}

    def _vectors(self, rgb, pending):
        if self.model and pending:
            try:
                return list(self.model.embeddings(rgb, pending))
            except (ServiceError, cv2.error, OSError, RuntimeError, ValueError):
                self.info["reason"] = "sface_unavailable"
                self.model = None
        return [None] * len(pending)

    def _rank(self, vector):
        grouped = {}
        if vector is not None:
            for key, gallery in self.anchors.items():
                root = self.people.root(key)
                score = max(float(v @ vector) for v in gallery)
                if root not in grouped or score > grouped[root][0]:
                    grouped[root] = (score, key)
            for root, score in self.people.reference_scores(vector).items():
                if root in grouped and score > grouped[root][0]:
                    grouped[root] = (score, grouped[root][1])
        return grouped

    def assign(self, rgb, gray, found, ms, *, cut=False, alternatives=None):
        """One face per group per frame. Never use old positions across gaps or seeks."""
        faces = sorted(found, key=lambda f: -f.box[2] * f.box[3])[: self.MAX_VISIBLE]
        faces.sort(key=lambda f: f.box[0])
        previous, self.active = self.active, {}
        patches = [focus._patch(gray, f) for f in faces]
        continuous, nearby, unverified = {}, {}, {}
        if not cut:
            for i, face in enumerate(faces):
                matches = [
                    k
                    for k, old in previous.items()
                    if 0 <= ms - old.seen <= 450 and iou(old.box, face.box) >= 0.45
                ]
                if len(matches) != 1:
                    continue
                track = matches[0]
                if any(
                    iou(other.box, previous[track].box) > 0.25 for other in faces if other is not face
                ):
                    continue
                # Follow a continuous head turn even if a profile looks unlike
                # the original frontal anchor. Never keep this vector on a cut.
                old = previous[track]
                if (
                    ms - old.seen <= 150
                    and iou(old.box, face.box) >= 0.68
                    and patches[i] is not None
                    and old.patch is not None
                    and float(old.patch @ patches[i]) >= 0.65
                ):
                    unverified[i] = track
                if (
                    ms - old.seen <= 170
                    and old.recent is not None
                    and iou(old.box, face.box) > 0.58
                    and patches[i] is not None
                    and old.patch is not None
                    and float(old.patch @ patches[i]) >= 0.60
                ):
                    nearby[i] = track
                if focus._similar(previous[track].patch, patches[i]):
                    continuous[i] = track

        # Appearance and position are a cheap short-lived cache, never re-identification.
        chosen = {
            i: k
            for i, k in continuous.items()
            if ms - previous[k].checked < (750 if k in self.anchors else 180)
        }
        pending = [i for i in range(len(faces)) if i not in chosen]
        vectors = dict(zip(pending, self._vectors(rgb, [faces[i] for i in pending]), strict=True))
        used = {self.people.root(k) for k in chosen.values()}
        candidates = []
        confident = set()
        uncertain = set()
        for i, vector in vectors.items():
            grouped = self._rank(vector)
            # Hybrid already detected this same face with YuNet. An extreme
            # pose can misplace mesh iris centres. Only an unambiguous, strong
            # second alignment may rescue a weak first match.
            alt = (alternatives or {}).get(id(faces[i]))
            best_so_far = max((s for s, _ in grouped.values()), default=-1.0)
            if alt is not None and self.anchors and best_so_far < 0.48:
                second = self._vectors(rgb, [alt])[0]
                other = self._rank(second)
                scores = sorted(other.values(), reverse=True)
                if (
                    scores
                    and scores[0][0] >= 0.55
                    and (len(scores) < 2 or scores[0][0] - scores[1][0] >= 0.10)
                ):
                    vector = vectors[i] = second
                    grouped = other
                    best_so_far = scores[0][0]
            if best_so_far < 0.48 and self.anchors:
                second = self.alignment.match(self.model, self.people, rgb, faces[i], ms)
                if second is not None:
                    vector = vectors[i] = second
                    grouped = self._rank(vector)
            if vector is None:
                carry = continuous.get(i) or unverified.get(i)
                if carry and self.people.root(carry) not in used:
                    chosen[i] = carry
                    used.add(self.people.root(carry))
                continue
            local = nearby.get(i)
            if local in self.anchors:
                continuity = float(previous[local].recent @ vector)
                root = self.people.root(local)
                if continuity >= 0.48 and continuity > grouped[root][0]:
                    grouped[root] = (continuity, local)
            # Duplicate tracks of one person must not compete for first and
            # second place. Preserve the actual trajectory when it continues.
            scores = sorted(grouped.values(), reverse=True)
            if not scores:
                continue
            best, key = scores[0]
            if i in continuous and self.people.root(continuous[i]) == self.people.root(key):
                key = continuous[i]
            margin = best - (scores[1][0] if len(scores) > 1 else -1.0)
            stable = continuous.get(i) == key
            if best >= (0.39 if stable else 0.48) and margin >= (0.045 if stable else 0.085):
                candidates.append((best, i, key))
                # Add a second pose only on a unique strong match. The first
                # template is immutable; new samples must still match it.
                if (
                    best >= 0.61
                    and margin >= 0.14
                    and best < 0.91
                    and key in self.anchors
                    and float(self.anchors[key][0] @ vector) >= 0.47
                ):
                    confident.add(i)
            elif best >= 0.39:
                uncertain.add(i)
        for _, i, key in sorted(candidates, reverse=True):
            if self.people.root(key) not in used:
                chosen[i] = key
                used.add(self.people.root(key))
            else:
                uncertain.add(i)

        linked = []
        for i, face in enumerate(faces):
            if i in uncertain:
                continue
            key = chosen.get(i)
            vector = vectors.get(i)
            if key is None:
                # Do not re-use an ID after a scene change without a positive match.
                # An uninterrupted track that now has landmarks may get its first anchor.
                old = continuous.get(i) or unverified.get(i)
                if old and self.people.root(old) not in used and old not in self.anchors:
                    key = old
                else:
                    self.last_id += 1
                    key = f"f{self.last_id}"
                if vector is not None and len(self.anchors) < self.MAX_ANCHORS:
                    self.anchors[key] = [vector]
            elif i in confident:
                gallery = self.anchors[key]
                gallery.append(vector)
                if len(gallery) > 4:
                    del gallery[1]
            if any(self.people.root(k) == self.people.root(key) for k in self.active):
                continue
            old = previous.get(key)
            start = cut or not old or ms - old.seen > 450 or iou(old.box, face.box) < 0.12
            state = Visible(
                face.box,
                patches[i],
                ms,
                ms if i in vectors or not old else old.checked,
                Motion(self.flow) if start else old.motion,
                vector if start or vector is not None else old.recent,
            )
            self.active[key] = state
            linked.append((key, face, state.motion, start))
        self.people.together(self.active)
        for i, face in enumerate(faces):
            key = chosen.get(i)
            old = unverified.get(i)
            if (
                key in self.active
                and old
                and old != key
                and old not in self.anchors
                and old not in self.active
                and i in confident
            ):
                self.people.recover(old, key)
        # A held last good vector is a motion cache, not a fresh observation.
        for key, face, _, _ in linked:
            i = next(i for i, f in enumerate(faces) if f is face)
            if vectors.get(i) is not None:
                self.people.observe(key, ms, vectors[i], face=face, gray=gray)
        return linked, previous.keys() - self.active.keys(), bool(uncertain)
