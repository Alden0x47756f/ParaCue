"""Track-specific upper-body and hand geometry from the existing visual frame."""

from __future__ import annotations

from dataclasses import dataclass
from math import dist

import cv2
import numpy as np

from .body import associate, folded, hand_position, mouth_anchor, visible
from .posture_model import features


class CropMotion:
    """For a single face with hidden wrists, refresh on motion and at least once per second."""

    def __init__(self):
        self.previous = None
        self.last = -2000
        self.until = -1

    def need(self, t, rgb, box):
        h, w = rgb.shape[:2]
        x, y, bw, bh = np.asarray(box) * [w, h, w, h]
        cx, cy, size = x + 0.5 * bw, y + 0.6 * bh, max(bw, bh)
        roi = rgb[
            max(0, round(cy - size)) : round(cy + size), max(0, round(cx - size)) : round(cx + size)
        ]
        if not roi.size:
            return True
        small = cv2.cvtColor(cv2.resize(roi, (48, 48)), cv2.COLOR_RGB2GRAY)
        if self.previous is not None:
            delta = cv2.absdiff(small, self.previous)
            delta[13:32, 16:32] = 0
            if np.count_nonzero(delta > 30) >= 155:
                self.until = t + 290
        self.previous = small
        if t <= self.until or t - self.last >= 950:
            self.last = t
            return True
        return False


def crop(det, rgb, center, margin):
    cx, cy = center
    x, y = max(0, round(cx - margin)), max(0, round(cy - margin))
    end_x, end_y = round(cx + margin), round(cy + margin)
    if end_x <= x or end_y <= y:
        return
    roi = rgb[y:end_y, x:end_x]
    if roi.size:
        h, w = roi.shape[:2]
        for hand in det.hands.detect(det.image(roi)).hand_landmarks:
            yield np.array([(x + p.x * w, y + p.y * h, p.z * w) for p in hand])


@dataclass(slots=True)
class Observation:
    row: np.ndarray
    wrist: bool
    hand: np.ndarray | None
    kind: str | None


class Scene:
    """Run pose once. Check all visible wrists, including those of untracked bystanders."""

    def __init__(self, det, rgb, boxes):
        self.det = det
        self.raw = rgb
        self.rgb = det.scaled(rgb)
        h, w = self.rgb.shape[:2]
        self.poses = det.pose.detect(det.image(self.rgb)).pose_landmarks
        self.owners = associate(self.poses, boxes)
        self.single = len(boxes) == 1
        self.wrists = [
            (p.x * w, p.y * h, pose) for pose in self.poses for p in pose[15:17] if visible(p)
        ]

    def observe(self, frame, allow_extra):
        """Return no observation on ambiguous ownership. Folded arms take priority."""
        h, w = self.rgb.shape[:2]
        face = frame.face
        x, y, bw, bh = face.box
        box = (x * w, y * h, bw * w, bh * h)
        size = max(box[2:])
        if min(box[2:]) < 28:
            return None
        pose = self.owners.get(frame.track)
        if pose is not None and folded(pose, w, h):
            return "arms_folded"
        center = ((x + bw / 2) * w, (y + bh * 0.68) * h)
        nearby = sorted(
            (dist(center, (u, v)), u, v)
            for u, v, owner in self.wrists
            if owner is pose and dist(center, (u, v)) < 1.18 * size
        )
        solo = self.single and len(self.poses) <= 1 and (pose is not None or not self.poses)
        if not nearby and not solo:
            return None
        mouth = mouth_anchor(face, frame.detected)
        lip = None if mouth is None else (mouth[0] * w, mouth[1] * h)
        # The ordinary crop and the wrist-guided retry have the same ownership rules.
        scans = []
        if nearby:
            _, u, v = nearby[0]
            aim = (0.62 * center[0] + 0.38 * u, 0.62 * center[1] + 0.38 * v)
            scans = [(center, 1.125 * size), (aim, 0.83 * size)]
        elif allow_extra and not self.wrists:
            scans = [(center, 1.05 * size)]
        hand = kind = None
        for aim, margin in scans:
            conflict = False
            for pts in crop(self.det, self.rgb, aim, margin):
                owners = [
                    owner for u, v, owner in self.wrists if dist((u, v), pts[0, :2]) < 0.38 * size
                ]
                if any(owner is not pose for owner in owners):
                    conflict = True
                    continue
                if nearby and not owners:
                    continue
                site = hand_position(pts[:, :2], box, lip)
                if hand is None or site:
                    hand, kind = pts, site
                if site:
                    break
            if hand is not None:
                break
            if conflict:
                return None
        if (
            hand is None
            and not nearby
            and solo
            and allow_extra
            and pose is not None
            and len(self.wrists) == 1
        ):
            # One wrist far away, the second occluded. Use the original-resolution image.
            hand, kind = self._hidden_hand(face, mouth)
        elif hand is not None:
            hand = self._relative(hand, box)
        return Observation(features(face, mouth, pose, hand, w, h), bool(nearby), hand, kind)

    @staticmethod
    def _relative(points, box):
        x, y, bw, bh = box
        out = np.empty_like(points, dtype=np.float32)
        out[:, :2] = (points[:, :2] - [x, y]) / [bw, bh]
        out[:, 2] = points[:, 2] / max(bw, bh)
        return out

    def _hidden_hand(self, face, mouth):
        h, w = self.raw.shape[:2]
        box = np.asarray(face.box) * [w, h, w, h]
        x, y, bw, bh = box
        size = max(bw, bh)
        center = (x + 0.5 * bw, y + 0.60 * bh)
        lip = None if mouth is None else np.asarray(mouth) * [w, h]
        u, v, _ = self.wrists[0]
        wrist = (u * w / self.rgb.shape[1], v * h / self.rgb.shape[0])
        for pts in crop(self.det, self.raw, center, 1.15 * size):
            if dist(pts[0, :2], wrist) < 0.38 * size:
                continue
            if kind := hand_position(pts[:, :2], box, lip):
                return self._relative(pts, box), kind
        return None, None
