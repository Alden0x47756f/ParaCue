"""Optional upper-body observations. The model pool owns only stateless image detectors."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from math import dist, isfinite

import cv2
import numpy as np

from ..core.clock import Sampler
from ..core.events import Draft

HZ = 4
MIN_CONFIDENCE = 0.6
SOURCE = "mediapipe-pose-full+hands-1"


def visible(p):
    return (
        0 <= p.x <= 1
        and 0 <= p.y <= 1
        and (p.visibility or 0) >= MIN_CONFIDENCE
        and (p.presence or 0) >= MIN_CONFIDENCE
    )


def associate(poses, boxes):
    """Accept a unique nose-to-track assignment in both directions."""
    matches = defaultdict(list)
    for pose in poses:
        if not all(visible(pose[i]) for i in (0, 11, 12)):
            continue
        nose = pose[0]
        candidates = [
            key for key, (x, y, w, h) in boxes.items() if x < nose.x < x + w and y < nose.y < y + h
        ]
        if len(candidates) == 1:
            matches[candidates[0]].append(pose)
    return {key: items[0] for key, items in matches.items() if len(items) == 1}


def folded(pose, width, height):
    """Both elbows below the shoulders, wrists crossed toward opposite upper arms."""
    if not all(visible(pose[i]) for i in range(11, 17)):
        return False
    left, right, le, re, lw, rw = [(p.x * width, p.y * height) for p in pose[11:17]]
    span = dist(left, right)
    if span < 32 or abs(left[0] - right[0]) < 0.75 * span:
        return False
    # In a three-quarter view, wrists can cross well to the side of the torso.
    # Use the elbow span, and require forearms to cross by a visible margin.
    separation = le[0] - re[0]
    if abs(separation) < 0.55 * span or (rw[0] - lw[0]) / separation < 0.14:
        return False
    for shoulder, elbow, wrist, other, opposite_elbow in (
        (left, le, lw, right, re),
        (right, re, rw, left, le),
    ):
        reach = (wrist[0] - elbow[0]) / (opposite_elbow[0] - elbow[0])
        if not (0.5 < reach < 1.4 and elbow[1] - shoulder[1] > 0.34 * span):
            return False
        if not (other[1] - span * 0.16 < wrist[1] < opposite_elbow[1] + span * 0.2):
            return False
        if abs(wrist[0] - opposite_elbow[0]) > 0.66 * span:
            return False
    return True


def mouth_anchor(face, detected):
    """Use the two lip corners from the same detection as the face box."""
    if detected is not None and detected.landmarks5 is not None:
        return detected.landmarks5[3:5, :2].mean(axis=0)
    if face.mesh is not None and len(face.mesh) > 291:
        return face.mesh[[61, 291], :2].mean(axis=0)
    return None


def hand_position(hand, box, mouth=None):
    """Use all finger joints. A fist near the lips can have its fingertips at chin height."""
    x, y, w, h = box
    points = [((u - x) / w, (v - y) / h) for u, v in hand]
    lips = (0.5, 0.74)
    if mouth is not None:
        mx, my = (mouth[0] - x) / w, (mouth[1] - y) / h
        if 0.1 <= mx <= 0.9 and 0.48 <= my <= 0.9:
            lips = (float(mx), float(my))
    mx, my = lips
    # A hand at the temple can overlap the mouth in a profile shot.
    if abs(mx - 0.5) > 0.15 and any(0 <= u <= 1 and 0 <= v < my - 0.3 for u, v in points):
        return "hand_at_cheek"
    palm = np.asarray([points[i] for i in (0, 1, 5, 9, 13, 17)], dtype=np.float32)
    across_lips = cv2.pointPolygonTest(cv2.convexHull(palm), lips, False) >= 0
    # Include the distance from the joint centre to the outside of the finger.
    # Below the lips the decision boundary is halfway toward the bottom of the jaw.
    radius = min(0.16, (1 - my) / 2)
    near_lips = any(((u - mx) / 0.22) ** 2 + ((v - my) / radius) ** 2 <= 1 for u, v in points[1:])
    if across_lips or near_lips:
        return "hand_at_mouth"
    if sum(abs(u - mx) <= 0.3 and my + radius <= v <= 1.2 for u, v in points[1:]) >= 2:
        return "hand_at_chin"
    if sum(0.32 <= abs(u - 0.5) <= 0.65 and 0.04 <= v <= 0.93 for u, v in points[1:]) >= 2:
        return "hand_at_cheek"
    return None


def recognize(poses, boxes, width, height, hands_near, mouths=None, *, owners=None):
    result = {}
    # Even a bystander's wrist can enter the chosen face crop. Check all visible wrists.
    wrists = [(p.x * width, p.y * height, pose) for pose in poses for p in pose[15:17] if visible(p)]
    if owners is None:
        owners = associate(poses, boxes)
    for key, pose in owners.items():
        x, y, w, h = boxes[key]
        size = max(w * width, h * height)
        if min(w * width, h * height) < 28 or not isfinite(size):
            continue
        if folded(pose, width, height):
            result[key] = "arms_folded"
            continue
        center = ((x + w / 2) * width, (y + h * 0.68) * height)
        if not any(owner is pose and dist(center, (u, v)) < size * 1.18 for u, v, owner in wrists):
            continue
        for hand in hands_near(center, size):
            near = [owner for u, v, owner in wrists if dist((u, v), hand[0]) < size * 0.38]
            if not near or any(other is not pose for other in near):
                continue
            anchor = mouths.get(key) if mouths else None
            mouth = None if anchor is None else (anchor[0] * width, anchor[1] * height)
            if kind := hand_position(hand, (x * width, y * height, w * width, h * height), mouth):
                result[key] = kind
                break
    return result


class Landmarks:
    def __init__(self, registry):
        import mediapipe as mp

        self.mp = mp
        vision = mp.tasks.vision

        def base(name):
            return mp.tasks.BaseOptions(model_asset_buffer=registry.get(name).read_bytes())

        pose = vision.PoseLandmarkerOptions(base_options=base("pose_landmarker_full.task"), num_poses=4)
        hands = vision.HandLandmarkerOptions(base_options=base("hand_landmarker.task"), num_hands=2)
        self.pose = vision.PoseLandmarker.create_from_options(pose)
        try:
            self.hands = vision.HandLandmarker.create_from_options(hands)
        except Exception:
            self.pose.close()
            raise

    def close(self):
        self.pose.close()
        self.hands.close()

    def image(self, rgb):
        return self.mp.Image(image_format=self.mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb))

    @staticmethod
    def scaled(rgb):
        height, width = rgb.shape[:2]
        scale = min(1, 540 / height, 1120 / width)
        if scale < 1:
            height, width = max(1, round(height * scale)), max(1, round(width * scale))
            rgb = cv2.resize(rgb, (width, height))
        return rgb

    def detect(self, rgb, boxes, mouths=None, *, with_pose=False):
        rgb = self.scaled(rgb)
        height, width = rgb.shape[:2]
        poses = self.pose.detect(self.image(rgb)).pose_landmarks

        def hands_near(center, size):
            cx, cy = center
            margin = size * 1.125
            x, y = max(0, round(cx - margin)), max(0, round(cy - margin))
            roi = rgb[y : round(cy + margin), x : round(cx + margin)]
            if not roi.size:
                return
            for hand in self.hands.detect(self.image(roi)).hand_landmarks:
                yield [(x + p.x * roi.shape[1], y + p.y * roi.shape[0]) for p in hand]

        owners = associate(poses, boxes)
        kinds = recognize(poses, boxes, width, height, hands_near, mouths, owners=owners)
        if with_pose:
            return kinds, poses, owners, width, height
        return kinds


@dataclass(slots=True)
class _ArmSample:
    ms: int
    center: tuple[float, float]
    axis: tuple[float, float]
    span: float
    face_size: float
    joints: dict[int, tuple[float, float]]


def _arm_sample(ms, pose, poses, box, width, height):
    """A transient shoulder-relative projection. No landmark leaves this module."""

    def xy(p):
        return p.x * width, p.y * height

    if len(pose) < 17:
        return None
    left, right = xy(pose[11]), xy(pose[12])
    span = dist(left, right)
    size = max(box[2] * width, box[3] * height)
    if (
        min(box[2] * width, box[3] * height) < 28
        or not 0.8 * size <= span <= 5 * size
        or span < 32
        or abs(left[0] - right[0]) < 0.75 * span
    ):
        return None
    center = ((left[0] + right[0]) / 2, (left[1] + right[1]) / 2)
    ux, uy = (left[0] - right[0]) / span, (left[1] - right[1]) / span
    nose = xy(pose[0])
    # A face-only crop can produce a confident but collapsed or displaced torso.
    if abs(nose[0] - center[0]) > 0.65 * span or not 0.10 * span < center[1] - nose[1] < 1.25 * span:
        return None

    others = [xy(p) for other in poses if other is not pose for p in other[13:17] if visible(p)]
    joints = {}
    for shoulder, elbow, wrist in ((left, 13, 15), (right, 14, 16)):
        if (
            visible(pose[elbow])
            and visible(pose[wrist])
            and not 0.04 * span < dist(xy(pose[elbow]), xy(pose[wrist])) <= 1.35 * span
        ):
            continue
        for index, max_reach in ((elbow, 1.35), (wrist, 2.15)):
            p = pose[index]
            if not visible(p):
                continue
            point = xy(p)
            if any(dist(point, other) < 0.12 * span for other in others):
                continue
            if not 0.04 * span < dist(point, shoulder) <= max_reach * span:
                continue
            dx = (point[0] - shoulder[0]) / span
            dy = (point[1] - shoulder[1]) / span
            # Rotate both arms in the same shoulder axis, preserving left/right IDs.
            joints[index] = (dx * ux + dy * uy, dy * ux - dx * uy)
    return _ArmSample(ms, center, (ux, uy), span, size, joints) if joints else None


class ArmMotion:
    """Compare only consecutive usable samples of the same tracked arm joints."""

    def __init__(self):
        self.previous: dict[str, _ArmSample] = {}

    def retain(self, boxes, reset):
        if reset or not boxes:
            self.previous.clear()
        else:
            for track in self.previous.keys() - boxes.keys():
                del self.previous[track]

    def measure(self, ms, poses, owners, boxes, width, height):
        old, self.previous = self.previous, {}
        rows = []
        for key, pose in owners.items():
            now = _arm_sample(ms, pose, poses, boxes[key], width, height)
            if now is None:
                continue
            self.previous[key] = now
            prev = old.get(key)
            if prev is None or not 100 <= ms - prev.ms <= 450:
                continue
            # Do not bridge a sudden zoom, shoulder inversion or spatial jump.
            if (
                max(now.span, prev.span) > 1.35 * min(now.span, prev.span)
                or max(now.face_size, prev.face_size) > 1.35 * min(now.face_size, prev.face_size)
                or dist(now.center, prev.center) > 0.65 * min(now.span, prev.span)
                or dist(now.axis, prev.axis) > 0.6
            ):
                continue
            common = now.joints.keys() & prev.joints.keys()
            if not common:
                continue
            duration = (ms - prev.ms) / 1000
            speeds = [dist(now.joints[j], prev.joints[j]) / duration for j in common]
            if max(speeds) > 8:
                continue
            rows.append(
                Draft(
                    "body.motion",
                    ms,
                    {
                        "from_ms": prev.ms,
                        "arm_speed": round(sum(speeds) / len(speeds), 5),
                        "joints": len(common),
                    },
                    track=key,
                    source="mediapipe-pose-full/arm-speed-1",
                )
            )
        return rows


@dataclass
class Hold:
    kind: str
    start: int
    last: int
    count: int


class Body:
    def __init__(self, detector, begin, *, motion=False):
        self.detector = detector
        self.grid = Sampler(HZ, begin * 1000)
        self.holds = {}
        self.arm_motion = ArmMotion() if motion else None

    def forget(self, track):
        self.holds.pop(track, None)
        if self.arm_motion:
            self.arm_motion.previous.pop(track, None)

    def step(self, ms, rgb, boxes, reset=False, frames=()):
        if self.arm_motion:
            self.arm_motion.retain(boxes, reset or ms * 1000 <= self.grid.last)
        if reset or not boxes:
            self.holds.clear()
        else:
            for track in self.holds.keys() - boxes.keys():
                del self.holds[track]
        if not boxes or not self.grid.due(ms * 1000):
            return []
        mouths = {f.track: mouth_anchor(f.face, f.detected) for f in frames}
        if self.arm_motion:
            kinds, poses, owners, w, h = self.detector.detect(rgb, boxes, mouths, with_pose=True)
            return self.confirm(ms, kinds) + self.arm_motion.measure(ms, poses, owners, boxes, w, h)
        return self.confirm(ms, self.detector.detect(rgb, boxes, mouths))

    def confirm(self, ms, kinds):
        active = {}
        rows = []
        for track, kind in kinds.items():
            held = self.holds.get(track)
            if not held or held.kind != kind or ms - held.last > 450:
                held = Hold(kind, ms, ms, 0)
            held.last = ms
            held.count += 1
            active[track] = held
            if held.count >= 3 and ms - held.start >= 400:
                # Extend the same event. The store and timeline use its highest revision.
                rows.append(
                    Draft(
                        "body.action",
                        held.start,
                        {"kind": kind, "samples": held.count},
                        end=ms + 1,
                        track=track,
                        source=SOURCE,
                        rev=held.count - 2,
                    )
                )
        self.holds = active
        return rows
