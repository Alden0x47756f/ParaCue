"""Sparse re-identification within one running session.

The raw tracker remains the owner of geometry and temporal state.  We keep a
small in-memory gallery, and publish only a flat map of duplicate IDs to the
earliest matching track. No image, patch or embedding goes into this map.
"""

from __future__ import annotations

from collections import Counter
from itertools import combinations

import cv2
import numpy as np

from ..contracts import ServiceError
from . import focus
from .models import frame_quality, iou

# These are conservative cosine gates for grouping, not probabilities.
MAX_GROUPS = 128
SAMPLES = 8
PERIOD_MS = 1200
STARTUP_MS = 350


class People:
    """Merge only supported pairs. An exclusion follows the whole component."""

    def __init__(self):
        self.aliases = {}
        self.gallery = {}
        self.excluded = {}
        self.next = {}
        self.samples = 0
        self.support = Counter()

    @property
    def confirmed(self):
        return sorted((k for k, n in self.support.items() if n >= 2), key=lambda k: int(k[1:]))

    def root(self, key):
        return self.aliases.get(key, key)

    def together(self, keys):
        # This runs before comparing either face. A later bridge cannot merge
        # two people who shared a frame earlier in the session.
        roots = {self.root(key) for key in keys}
        for a, b in combinations(roots, 2):
            self.excluded.setdefault(a, set()).add(b)
            self.excluded.setdefault(b, set()).add(a)

    def due(self, key, ms):
        last = self.next.get(key)
        return last is None or ms >= last or ms < last - PERIOD_MS

    def seek(self):
        self.next.clear()

    @staticmethod
    def _keep(gallery, vector):
        # Keep the first two measurements, then favour varied poses over
        # hundreds of neighbouring frames from a single held expression.
        if len(gallery) < SAMPLES:
            gallery.append(vector)
        elif max(float(v @ vector) for v in gallery) < 0.92:
            similarity = np.asarray(gallery) @ np.asarray(gallery).T
            np.fill_diagonal(similarity, -1)
            gallery[2 + int(np.argmax(similarity[2:].max(axis=1)))] = vector

    def _combine(self, a, b):
        oldest, removed = sorted((a, b), key=lambda k: int(k[1:]))
        for v in self.gallery.pop(removed, ()):
            self._keep(self.gallery.setdefault(oldest, []), v)
        self.support[oldest] += self.support.pop(removed, 0)
        for key in list(self.aliases):
            if self.aliases[key] == removed:
                self.aliases[key] = oldest
        self.aliases[removed] = oldest
        for other in self.excluded.pop(removed, set()):
            self.excluded[other].discard(removed)
            self.excluded[other].add(oldest)
            self.excluded.setdefault(oldest, set()).add(other)
        self.next[oldest] = max(self.next.pop(removed, 0), self.next.get(oldest, 0))
        return oldest

    def recover(self, short, matched):
        """Attach an adjacent, previously unencoded fragment after a strong match."""
        a, b = self.root(short), self.root(matched)
        if a != b and a not in self.gallery and b not in self.excluded.get(a, ()):
            return self._combine(a, b)
        return b

    @staticmethod
    def _agreement(a, b):
        # The second best observation on *both* sides is important. A single
        # lucky match (often a profile or occlusion) must not join two galleries.
        scores = np.asarray(a) @ np.asarray(b).T
        left = np.sort(scores.max(axis=1))
        right = np.sort(scores.max(axis=0))
        if min(len(a), len(b)) < 2:
            if len(a) + len(b) < 3:
                return -1.0
            pair = left if len(a) > 1 else right
            return float(pair[-2]) if pair[-2] >= 0.68 else -1.0
        strength = min(left[-2], right[-2])
        if scores.max() < 0.54 or strength < 0.46:
            return -1.0
        return float(0.6 * strength + 0.4 * scores.max())

    def reference_scores(self, vector):
        """Require two agreeing poses before an alternate alignment can recover a face."""
        if vector is None:
            return {}
        scores = {}
        for key, refs in self.gallery.items():
            if len(refs) >= 2:
                best, second = sorted(np.asarray(refs) @ vector, reverse=True)[:2]
                if second >= 0.40:
                    scores[key] = float((best + second) / 2)
        return scores

    def likely(self, vector):
        ranked = sorted(self.reference_scores(vector).items(), key=lambda v: -v[1])
        if not ranked:
            return None
        key, best = ranked[0]
        if best >= 0.53 and (len(ranked) < 2 or best - ranked[1][1] >= 0.10):
            return key
        return None

    def observe(self, key, ms, vector, *, face=None, gray=None):
        key = self.root(key)
        if vector is None or not self.due(key, ms):
            return key
        if key not in self.gallery and len(self.gallery) >= MAX_GROUPS:
            return key
        vector = np.asarray(vector, dtype=np.float32).reshape(-1)
        norm = np.linalg.norm(vector)
        if not np.isfinite(norm) or norm < 1e-6:
            return key
        vector = vector / norm
        g = self.gallery.setdefault(key, [])
        if g and max(float(v @ vector) for v in g) < 0.39:
            # A temporary bad alignment must not act as a bridge between two
            # unrelated people. Keep the existing references and retry later.
            self.next[key] = ms + STARTUP_MS
            return key
        self._keep(g, vector)
        if face is None or (
            gray is not None and frame_quality(face.box, gray.shape, face.pose, gray) >= 0.65
        ):
            self.support[key] += 1
        self.samples += 1
        self.next[key] = ms + (STARTUP_MS if len(g) < 3 else PERIOD_MS)
        if len(self.gallery) < 2:
            return key
        candidates = []
        for other, reference in self.gallery.items():
            if other == key or other in self.excluded.get(key, ()):
                continue
            score = self._agreement(g, reference)
            if score >= 0:
                candidates.append((score, other))
        candidates.sort(reverse=True)
        if not candidates:
            return key
        best, match = candidates[0]
        # A weak singleton must not indefinitely veto a clear match against
        # multiple good poses. For two competing established groups, require
        # direct agreement between them too, not merely a chain through us.
        if len(candidates) > 1 and best - candidates[1][0] < 0.08:
            close = [other for score, other in candidates if best - score < 0.08]
            established = [k for k in close if self.support[k] >= 2]
            if len(established) == 1 and best >= 0.68:
                match = established[0]
                if any(k in self.excluded.get(match, ()) for k in close):
                    return key
            elif (
                best < 0.65
                or len(close) > 4
                or any(
                    b in self.excluded.get(a, ())
                    or self._agreement(self.gallery[a], self.gallery[b]) < 0.58
                    for a, b in combinations(close, 2)
                )
            ):
                return key
            else:
                match = min(close, key=lambda k: int(k[1:]))
        return self._combine(key, match)


class SecondLook:
    """Targeted fallback for profiles or a bad mesh. Never enrol from a rescue alone."""

    def __init__(self, pool):
        self.pool = pool
        self.tried = []
        self.count = 0
        self.recovered = 0
        self.disabled = False

    def match(self, model, people, rgb, face, ms):
        if self.disabled or not model or not people.gallery or not hasattr(self.pool, "detector"):
            return None
        h, w = rgb.shape[:2]
        dims = np.array((w, h), np.float32)
        size = np.asarray(face.box[2:]) * dims
        if min(size) < 44:
            return None
        self.tried = [(box, t) for box, t in self.tried if 0 <= ms - t < 700]
        if len(self.tried) >= 4 or any(iou(box, face.box) > 0.25 for box, _ in self.tried):
            return None
        self.tried.append((face.box, ms))
        self.count += 1
        # A 384px square with context leaves enough separation between
        # profile landmarks. Associate the crop only with a unique central face.
        xy = np.asarray(face.box[:2]) * dims
        side = max(size) * 2.4
        origin = xy + (size - side) * 0.5
        scale = 384 / side
        transform = np.array([[scale, 0, -origin[0] * scale], [0, scale, -origin[1] * scale]])
        target = [*((xy - origin) / side), *(size / side)]
        x, y, bw, bh = target
        try:
            crop = cv2.warpAffine(rgb, transform, (384, 384), borderMode=cv2.BORDER_REPLICATE)
            hits = []
            for candidate in self.pool.detector().detect(crop):
                a, b, c, d = candidate.box
                if (
                    x <= a + c / 2 <= x + bw
                    and y <= b + d / 2 <= y + bh
                    and iou(target, candidate.box) >= 0.35
                ):
                    hits.append(candidate)
            if len(hits) != 1:
                return None
            vector = next(model.embeddings(crop, hits), None)
        except (
            ServiceError,
            cv2.error,
            OSError,
            KeyError,
            ImportError,
            RuntimeError,
            ValueError,
            AttributeError,
        ):
            self.disabled = True
            return None
        if people.likely(vector) is None:
            return None
        self.recovered += 1
        return vector


class SparseMatcher:
    """Use existing landmarks and only encode at starts, on changes or periodically."""

    def __init__(self, pool):
        self.pool = pool
        self.alignment = SecondLook(pool)
        self.model = None
        self.reason = None
        self.previous = None
        self.checked = None
        self.period = STARTUP_MS
        self.patch = None
        self.track = None

    def sample(self, rgb, gray, face, key, ms, *, locked=None, people=None):
        if self.reason or (face.landmarks5 is None and (face.mesh is None or len(face.mesh) <= 473)):
            return None, False
        if self.track == key and self.checked is not None and 0 <= ms - self.checked < 180:
            return None, False
        if min(face.box[2] * rgb.shape[1], face.box[3] * rgb.shape[0]) < 48:
            return None, False
        patch = focus._patch(gray, face)
        continuous = self.track == key and self.checked is not None and ms >= self.checked
        stable = continuous and patch is not None and self.patch is not None
        similarity = float(patch @ self.patch) if stable else -1.0
        if continuous and ms - self.checked < self.period and similarity >= 0.55:
            return None, False
        try:
            model = locked.model if locked else self.model
            if model is None:
                if locked:
                    return None, False
                self.model = model = focus.SFace(self.pool)
            vector = next(model.embeddings(rgb, [face]), None)
        except (
            ServiceError,
            cv2.error,
            OSError,
            KeyError,
            ImportError,
            RuntimeError,
            ValueError,
            AttributeError,
        ):
            self.reason = "sface_unavailable"
            return None, False
        if not locked and people and people.gallery and not people.likely(vector):
            # Positions, the brief track ID and expression features all belong
            # to the original detector. Only the comparison uses the second view.
            recovered = self.alignment.match(model, people, rgb, face, ms)
            if recovered is not None:
                vector = recovered
        if vector is None:
            return None, False
        # The same bounding box can contain the other speaker after a reverse
        # shot. Require independent evidence of a large visual change.
        replaced = False
        if not locked and stable and self.previous is not None:
            previous = float(vector @ self.previous)
            reference = people.gallery.get(people.root(key), []) if people else []
            strongest = max((float(v @ vector) for v in reference), default=previous)
            replaced = similarity < 0.52 and max(previous, strongest) < 0.36
            if not replaced and people and strongest < 0.39:
                replaced = any(
                    float(v @ vector) >= 0.60
                    for k, g in people.gallery.items()
                    if k != people.root(key)
                    for v in g
                )
        self.period = (
            PERIOD_MS
            if continuous
            and not replaced
            and people
            and len(people.gallery.get(people.root(key), [])) >= 2
            else STARTUP_MS
        )
        self.previous, self.patch, self.checked, self.track = vector, patch, ms, key
        return vector, replaced
