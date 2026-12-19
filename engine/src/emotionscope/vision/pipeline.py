from __future__ import annotations

import time
from collections import Counter, deque
from dataclasses import dataclass

import cv2
import numpy as np

from ..contracts import ServiceError, wants_gpu
from ..core.clock import Sampler
from ..core.events import Draft, quality
from .batching import BatchPlan
from .focus import Focus
from .groups import FaceGroups
from .identity import People, SparseMatcher
from .models import Face, FaceCrop, frame_quality, iou, retry_landmarks
from .motion import Motion
from .temporal import MODEL, RECOVERY_MS, Temporal

SOURCE = {"face.au": "pyfeat-2.8", "face.expression": "pyfeat-2.8", "face.action": "motion-1"}


@dataclass(slots=True)
class Frame:
    t: int
    rgb: np.ndarray
    gray: np.ndarray
    source: str
    track: str
    motion: Motion
    events: list
    face: Face
    duplicate: bool
    due: bool
    detected: Face | None = None
    prediction: tuple | None = None
    restart: bool = False
    resume_window: bool = False
    observation: np.ndarray | None = None
    recropped: bool = False


class Visual:
    region = None

    def __init__(self, pool, request, begin, still=False):
        self.pool = pool
        self.request = request
        self.region = getattr(request, "visual_region", None)
        self.still = still
        self.enabled = set(request.modules)
        self.mode = request.vision
        self.backend = "auto" if wants_gpu(request, "pyfeat") else "cpu"
        if hasattr(pool, "prepare"):
            pool.prepare(request)
        self.hz = request.sampling.expression_hz
        self.throttle = Sampler(self.hz, begin * 1000)
        self.motion = Motion(request.sampling.optical_flow)
        self.classify = (
            bool(self.enabled & {"face.au", "face.expression", "state.expression"})
            or self.mode == "pyfeat"
        )
        self.track_number = 1
        self.selected = request.selected_point
        self.focus = None
        self.tracked = None
        self.multiple = False
        self.need_selection = False
        self.missed_selection = False
        # The audio decoder runs ahead. Keep short source-time intervals, not
        # a global "speaking now" flag. A new Visual (including on seek) starts empty.
        self.voice = deque(maxlen=256)
        self.last_voice_probe = None
        self.group_positions = {}
        self.prev_small = None
        self.last_gray = None
        self.last_success = None
        self.retry_budget = 0
        self.retry_anchor = None
        self.last_expr = None
        self.last_status = None
        self.failures = {}
        self.runtime = {}
        self.counts = Counter()
        self.anchors = deque()
        self.cost = Counter()
        self.detector = None
        self.plan = BatchPlan(1, False)
        self.detection_plan = None
        self.warned = 0
        self.warm = False
        self._init()
        self.body = None
        if "body.action" in self.enabled and not still:
            self.runtime["body"] = {"backend": "cpu", "version": "Pose Full + Hands / 1"}
            try:
                self.body = self._init_body(pool.body_landmarker(), begin)
            except (ServiceError, OSError, ImportError, KeyError, RuntimeError, ValueError, cv2.error):
                self._body_unavailable()
        self.temporal = self.dynamics = None
        if (
            self.classify
            and self.mode != "mediapipe"
            and not still
            and self.enabled & {"face.expression", "state.expression"}
        ):
            self.temporal = Temporal()
            reason = None if self.temporal.model is not None else "conv16_unavailable"
            self.runtime["conv16"] = {"backend": "cpu", "version": MODEL, "reason": reason}
            if reason:
                self.failures["conv16"] = reason
            if (
                not reason
                and "audio" in getattr(request, "channels", ())
                and {"face.au", "face.expression"}.issubset(self.enabled)
                and hasattr(self.pool.expr, "infer_context")
            ):
                from .dynamics import MODEL as DEEP_MODEL, Dynamics

                self.dynamics = Dynamics()
                self.runtime["deep32"] = {"backend": "cpu", "version": DEEP_MODEL}
                if self.dynamics.model is None:
                    self._dynamics_unavailable()
        self.groups = None
        if request.subject == "multi":
            self.groups = FaceGroups(pool, request.sampling.optical_flow)
            self.runtime["sface"] = self.groups.info
        self.people = self.groups.people if self.groups is not None else People()
        self.matcher = None if still or self.groups else SparseMatcher(pool)

    @property
    def track(self):
        return "f" + str(self.track_number)

    def speaking_at(self, ms):
        return any(start <= ms < end for start, end in reversed(self.voice))

    def _automatic(self, faces, rgb, gray, ms):
        """Pick one face for display. This never asserts speaker identity."""
        if self.tracked is not None:
            ranked = sorted(faces, key=lambda f: iou(self.tracked, f.box), reverse=True)
            overlap = iou(self.tracked, ranked[0].box)
            # Detectors can emit a near-duplicate of the same bounding box.
            runner_up = next(
                (iou(self.tracked, f.box) for f in ranked[1:] if iou(ranked[0].box, f.box) < 0.85),
                0,
            )
            # Require a clear spatial match if several faces are in contention,
            # or if the track has just returned from a brief absence.
            strict = (
                len(faces) > 1 or self.multiple or (self.last_status and self.last_status[0] != "ok")
            )
            if overlap >= (0.32 if strict else 0.12) and overlap - runner_up >= 0.10:
                return ranked[0], True, None
        if len(faces) == 1:
            return faces[0], False, None

        candidates = []
        for f in faces:
            area = f.box[2] * f.box[3]
            q = frame_quality(f.box, gray.shape, f.pose, gray)
            score = f.score if f.score is not None else 1.0
            candidates.append((f, area * q * score, q))
        candidates.sort(key=lambda c: (c[2] < 0.19, -c[1], c[0].box[0], c[0].box[1]))
        primary = candidates[0][0]
        ready = {}
        visible = [f for f, _, q in candidates[:3] if q >= 0.30]
        if len(visible) >= 2 and self.speaking_at(ms):
            # MediaPipe already has the mouth shapes. YuNet has only corners,
            # so on initial competition reuse Py-Feat's existing classifier and
            # keep the winning output for the normal expression path below.
            if self.mode == "pyfeat" and (
                self.last_voice_probe is None or ms - self.last_voice_probe >= 300
            ):
                self.last_voice_probe = ms
                try:
                    outputs = self._infer([(rgb, f) for f in visible])
                    ready = {id(f): out for f, out in zip(visible, outputs, strict=True)}
                except (MemoryError, OSError, RuntimeError, ValueError, cv2.error):
                    # A secondary face should never block the primary one.
                    self.counts["auto_voice_unavailable"] += 1
            mouths = []
            for f in visible:
                shape = ready[id(f)][2].shape if id(f) in ready else f.shape
                if not shape or "jawOpen" not in shape:
                    break
                mouths.append((f, max(0, shape["jawOpen"] - shape.get("mouthClose", 0))))
            mouths.sort(key=lambda item: item[1], reverse=True)
            if (
                len(mouths) == len(visible)
                and mouths[0][1] >= 0.16
                and mouths[0][1] - mouths[1][1] >= 0.08
            ):
                self.counts["auto_voice_hint"] += 1
                speaker = mouths[0][0]
                return speaker, False, ready.get(id(speaker))
        self.counts["auto_visible"] += 1
        return primary, False, ready.get(id(primary))

    def _init_body(self, detector, begin):
        from .body import Body

        motion = "body.motion" in self.enabled
        if self.request.body_model == "classic":
            return Body(detector, begin, motion=motion)
        from .posture import TemporalBody
        from .posture_model import MODEL, weights

        try:
            network = weights()
        except (ImportError, OSError, ValueError, RuntimeError):
            self._body_fallback("body_temporal_unavailable")
            return Body(detector, begin, motion=motion)
        objects = None
        self.runtime["body"]["version"] = MODEL
        if self.request.body_model == "temporal_filtered":
            try:
                objects = self.pool.held_objects()
                self.runtime["body"]["version"] = MODEL + " + EfficientDet Lite0"
            except (ServiceError, OSError, ImportError, KeyError, RuntimeError, ValueError, cv2.error):
                self._body_fallback("body_filter_unavailable")
        return TemporalBody(detector, begin, network, objects, motion=motion)

    def _body_fallback(self, reason):
        self.failures["body"] = reason
        self.runtime["body"]["reason"] = reason

    def _body_unavailable(self):
        self.body = None
        self.failures["body"] = "body_unavailable"
        self.runtime["body"].update(backend="off", reason="body_unavailable")

    def _dynamics_unavailable(self):
        self.dynamics = None
        self.failures["deep32"] = "deep32_unavailable"
        self.runtime["deep32"].update(backend="off", reason="deep32_unavailable")

    def _landmarker(self):
        model = self.pool.landmarker()
        self.runtime["mediapipe"] = {
            "backend": getattr(model, "device", "cpu"),
            "version": "float16/1",
            "reason": getattr(model, "reason", None),
        }

    def _init(self):
        if self.mode != "pyfeat":
            try:
                self._landmarker()
            except Exception as exc:
                if self.mode == "mediapipe":
                    raise
                self.failures["mediapipe"] = (
                    exc.error["code"] if isinstance(exc, ServiceError) else "landmarks_failed"
                )
                self.mode = "pyfeat"
                self.classify = True
        if not self.classify:
            return
        try:
            model = self.pool.classifier(self.backend)
            gpu = model.device == "cuda"
            limit = self.request.gpu_batch or 1
            if self.still or (self.request.mode == "live" and not self.request.follow_player):
                limit = 1
            elif self.request.mode == "live":
                # The playback scheduler groups only frames inside its 120 ms clock lead.
                limit = min(limit, 8)
            self.plan = BatchPlan(limit, gpu)
            self.runtime["pyfeat"] = {**model.runtime(), **self.plan.status()}
            if model.reason:
                self.failures["pyfeat"] = model.reason
            if wants_gpu(self.request, "yunet"):
                try:
                    if not gpu and not model.torch.cuda.is_available():
                        raise ServiceError("cuda_unavailable", "GPU 不可用。")
                    self.detector = self.pool.gpu_detector()
                except Exception as exc:
                    self.failures["yunet"] = (
                        exc.error["code"] if isinstance(exc, ServiceError) else "yunet_fallback"
                    )
            if self.detector is None:
                self.detector = self.pool.detector()
            if (self.detector.device == "cuda") != gpu:
                self.detection_plan = BatchPlan(limit, self.detector.device == "cuda")
            self.runtime["yunet"] = {
                "backend": self.detector.device,
                "version": "2023mar",
                "reason": self.failures.get("yunet"),
            }
        except Exception as exc:
            self.failures["pyfeat"] = (
                exc.error["code"] if isinstance(exc, ServiceError) else "classifier_failed"
            )
            self.classify = False
            self.plan = BatchPlan(1, False)
            self.runtime.pop("pyfeat", None)
            if self.mode == "pyfeat":
                self._landmarker()
                self.mode = "hybrid"

    def _fallback(self, reason):
        self.pool.cuda_yunet = self.detector = None
        self.pool.expr.to_cpu(reason)
        self.detector = self.pool.detector()
        self.runtime["yunet"] = {"backend": "cpu", "version": "2023mar", "reason": reason}
        self.runtime["pyfeat"] = {**self.pool.expr.runtime(), **self.plan.status()}
        self.failures["pyfeat"] = reason

    def _detector_cpu(self, reason):
        self.pool.cuda_yunet = None
        self.detector = self.pool.detector()
        self.runtime["yunet"] = {"backend": "cpu", "version": "2023mar", "reason": reason}
        self.failures["yunet"] = reason

    def _detect(self, images):
        ts = time.perf_counter()
        if self.region:
            crops = [FaceCrop.for_frame(image, self.region) for image in images]
            images = [crop.view(image) for crop, image in zip(crops, images, strict=True)]
        plan = self.detection_plan or self.plan
        if self.detection_plan:
            plan.gate = self.plan.gate
        out = plan.map(
            images,
            lambda group: self.detector.detect_many(group),
            self.pool.expr.torch,
            self._detector_cpu if self.detection_plan else self._fallback,
            per_item=40,
        )
        if self.region:
            out = [
                [crop.restore(face) for face in group] for crop, group in zip(crops, out, strict=True)
            ]
        self.cost["yunet_ms"] += (time.perf_counter() - ts) * 1000
        return out

    def _landmarks(self, rgb):
        if not self.region:
            return self.pool.mp.detect(rgb)
        crop = FaceCrop.for_frame(rgb, self.region)
        return [crop.restore(face) for face in self.pool.mp.detect(crop.view(rgb))]

    def _infer(self, pairs):
        ts = time.perf_counter()
        infer = self.pool.expr.infer_context if self.dynamics else self.pool.expr.infer_many
        out = self.plan.map(pairs, infer, self.pool.expr.torch, self._fallback, count_runs=True)
        self.cost["model_ms"] += (time.perf_counter() - ts) * 1000
        return out

    def _attach(self, f, output):
        pred, au, geom, *context = output
        f.face.score = f.detected.score
        if self.mode == "pyfeat" or (self.groups and f.face.mesh is None):
            f.face = geom
            f.source = "pyfeat-2.8"
        if f.due:
            f.prediction = pred, au
            if self.dynamics:
                f.observation = context[0]
            self.counts["expression"] += 1

    def warmup(self, width=640, height=360):
        # Blank chips initialize kernels only. No warm-up evidence enters the tracker.
        if self.classify and not self.warm:
            scale = min(1.0, 1024 / max(width, height, 1))
            image = np.zeros((max(2, round(height * scale)), max(2, round(width * scale)), 3), np.uint8)
            self._detect([image])
            self._infer([(image, Face([0.0, 0.0, 1.0, 1.0]))])
            self.cost.clear()
            self.plan.peak = self.plan.batches = 0
            self.warm = True

    def resize(self, value):
        if self.plan.enabled:
            self.plan.limit = self.plan.requested = value
            self.plan.reason = None
            self.plan.reductions = self.warned = 0
            self.runtime["pyfeat"].update(self.plan.status())

    def restore(self, anchor):
        self.counts = Counter(anchor["counts"])
        self.track_number = anchor["track"]
        self.throttle = Sampler(self.hz, anchor["origin"])
        self.throttle.index = anchor.get("index", 0)
        self.selected = None
        self.anchors.append(anchor)

    def anchor_for(self, checkpoint):
        # Preserve a full temporal warmup before the last durable checkpoint.
        # Anchors contain only counters and time, never pixels or face geometry.
        before = (checkpoint - 36_000) * 1000
        while len(self.anchors) > 1 and self.anchors[1]["us"] <= before:
            self.anchors.popleft()
        if self.anchors and self.anchors[0]["us"] <= before:
            return self.anchors[0]
        return None

    def select(self, point, reference=None):
        self.selected = point
        self.missed_selection = False
        if point is None:
            self.focus = None
            self.runtime.pop("sface", None)
            self.new_track()
            self.multiple = self.need_selection = False
        elif reference is not None:
            # A file can be decoded ahead of the visible playhead. Pin the
            # actual clicked frame, not the next frame arriving in a batch.
            rgb = reference.value
            found = self._detect([rgb])[0] if self.mode == "pyfeat" else self._landmarks(rgb)
            picked = self._pick(found, rgb, cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY), reference.ms)
            if picked:
                if self.focus.anchor is not None:
                    self.tracked = None
                    self.need_selection = True
                else:
                    self.last_success = reference.ms

    def resume_focus(self, focus):
        # Seeking starts a fresh motion track, never a lock to old coordinates.
        self.selected = None
        if focus:
            self.focus = focus
            self.focus.retry_at = 0
            self.multiple = self.need_selection = True
            self.runtime["sface"] = focus.runtime()

    def selection_missed(self):
        self.selected = None
        if not self.focus:
            self.multiple = self.need_selection = True
            self.missed_selection = True

    def _pick(self, faces, rgb, gray, t):
        x, y = self.selected
        self.selected = None
        chosen = [
            f
            for f in faces
            if f.box[0] <= x <= f.box[0] + f.box[2] and f.box[1] <= y <= f.box[1] + f.box[3]
        ]
        if not chosen:
            self.selection_missed()
            return None
        face = min(chosen, key=lambda f: f.box[2] * f.box[3])
        self.missed_selection = False
        self.new_track()
        self.focus = Focus(self.pool, rgb, gray, face, t)
        self.runtime["sface"] = self.focus.runtime()
        self.tracked = face.box
        self.need_selection = False
        self.multiple = True
        return face

    def new_track(self):
        self.retry_budget = 0
        self.retry_anchor = None
        self.motion = Motion(self.request.sampling.optical_flow)
        self.tracked = self.last_success = self.last_expr = None
        self.track_number += 1
        self.throttle = Sampler(self.hz)
        self.last_status = None
        self.last_gray = None

    def missing(self, t, reason, status="unavailable", boxes=None):
        # Emit a boundary immediately and sparse heartbeats for long gaps.
        if (
            self.last_status
            and self.last_status[0] == reason
            and t - self.last_status[1] < 180
            and not boxes
        ):
            return []
        self.last_status = (reason, t)
        self.last_expr = None
        self.motion = Motion(self.request.sampling.optical_flow)
        self.counts[reason] += 1
        topics = self.enabled & {
            "face.expression",
            "face.au",
            "face.box",
            "face.pose",
            "face.shape",
            "face.mesh",
            "state.expression",
        }
        rows = [
            Draft(k, t, track=self.track, source="tracker", status=status, reason=reason)
            for k in sorted(topics)
        ]
        if boxes:
            rows.append(
                Draft(
                    "face.box",
                    t,
                    {"candidates": boxes},
                    track=None,
                    source="tracker",
                    status=status,
                    reason=reason,
                )
            )
        if "system.quality" in self.enabled:
            rows.append(quality(t, "vision", reason, status=status))
        return rows

    def step(self, sample):
        return self.analyze([sample])[0]

    def _views(self, samples):
        start = time.perf_counter()
        result = []
        for sample in samples:
            gray = cv2.cvtColor(sample.value, cv2.COLOR_RGB2GRAY)
            scene = FaceCrop.for_frame(gray, self.region).view(gray) if self.region else gray
            result.append((gray, cv2.resize(scene, (48, 32), interpolation=cv2.INTER_AREA)))
        return result, (time.perf_counter() - start) * 1000

    def analyze(self, samples, views=None):
        """Parallelize stateless models only. All associations run in source time."""
        if not samples:
            return []
        # Independent luminance/scene work can overlap GPU inference. Temporal
        # state stays exclusively on this thread, including motion and selection.
        work = views.submit(self._views, samples) if views and len(samples) >= 4 else None
        start = time.perf_counter()
        sets = {}
        if self.mode == "pyfeat":
            faces = self._detect([s.value for s in samples])
        else:
            faces = [self._landmarks(s.value) for s in samples]
            if self.groups and self.classify:
                # In split-screen video MediaPipe may only return the large face.
                # Keep its mesh where available and include other YuNet detections.
                detections = self._detect([s.value for s in samples])
                for sample, meshes, boxes in zip(samples, faces, detections, strict=True):
                    sets[id(sample.value)] = boxes
                    meshes.extend(d for d in boxes if all(iou(d.box, m.box) < 0.26 for m in meshes))
        self.cost["tracking_ms"] += (time.perf_counter() - start) * 1000
        images, cost = work.result() if work else self._views(samples)
        start = time.perf_counter()
        bookmark = (
            self.request.mode == "batch"
            and not self.multiple
            and self.groups is None
            and self.selected is None
            and (not self.anchors or samples[0].us - self.anchors[-1]["us"] >= 2_000_000)
        )
        prior = dict(self.counts) if bookmark else None
        before_infer = self.cost["model_ms"]
        timer, index = self.throttle, self.throttle.index
        entries = []
        for s, found, image in zip(samples, faces, images, strict=True):
            if self.groups is not None:
                entries.append(self._many(s, found, *image, boxes=sets.get(id(s.value))))
                continue
            frame = self._prepare(s, found, *image)
            if bookmark and not entries and not self.multiple:
                self.anchors.append(
                    {
                        "us": s.us,
                        "counts": prior,
                        "track": self.track_number,
                        "origin": self.throttle.origin,
                        "index": index if timer is self.throttle else 0,
                    }
                )
            if isinstance(frame, Frame):
                # A successful frame can also close the prior track or scene.
                # Process these boundaries before the new observation.
                events, frame.events = frame.events, []
                entries.append((events, [frame]))
            else:
                entries.append((frame, []))
        voice_infer = self.cost["model_ms"] - before_infer
        self.cost["association_ms"] += cost + (time.perf_counter() - start) * 1000 - voice_infer
        if self.classify:
            self.cost["classification_ms"] += voice_infer
            start = time.perf_counter()
            frames = [
                f
                for _, group in entries
                for f in group
                if f.detected is None and (f.due or self.mode == "pyfeat")
            ]
            if self.mode == "pyfeat":
                for f in frames:
                    f.detected = f.face
            elif frames:
                # One YuNet pass per image, and at most one assignment per detection.
                images = {id(f.rgb): f.rgb for f in frames}
                if not sets:
                    sets = dict(zip(images, self._detect(list(images.values())), strict=True))
                pairs = [(iou(f.face.box, d.box), f, d) for f in frames for d in sets[id(f.rgb)]]
                used = set()
                for overlap, f, d in sorted(pairs, key=lambda p: -p[0]):
                    if overlap >= 0.32 and f.detected is None and id(d) not in used:
                        f.detected = d
                        used.add(id(d))
            ready = [f for f in frames if f.detected is not None]
            if ready:
                predictions = self._infer([(f.rgb, f.detected) for f in ready])
                for f, output in zip(ready, predictions, strict=True):
                    self._attach(f, output)
            if frames:
                self.cost["classification_ms"] += (time.perf_counter() - start) * 1000
            self.runtime["pyfeat"].update(self.plan.status())
        rows = []
        # Process boundaries here, in source order. Preparation can look ahead
        # through several scene cuts in one GPU batch.
        for sample, (events, group) in zip(samples, entries, strict=True):
            if self.temporal:
                for event in events:
                    if event.reason == "scene_cut":
                        self.temporal.reset()
                        if self.dynamics:
                            self.dynamics.reset()
                    elif (
                        event.topic in ("face.expression", "state.expression") and event.status != "ok"
                    ):
                        self.temporal.interrupt(event.track, event.start, event.reason)
                        if self.dynamics:
                            self.dynamics.interrupt(event.track, event.start, event.reason)
            for f in group:
                events.extend(self._finish(f))
            if self.body:
                start = time.perf_counter()
                ambiguous = any(e.reason in ("face_uncertain", "face_limit") for e in events)
                reset = any(
                    e.reason == "scene_cut"
                    or (e.reason == "track_changed" and (not self.groups or not e.track))
                    for e in events
                )
                for f in group:
                    if f.restart:
                        self.body.forget(f.track)
                boxes = {} if ambiguous else {f.track: f.face.box for f in group}
                try:
                    filtering = getattr(self.body, "objects", None) is not None
                    actions = self.body.step(sample.ms, sample.value, boxes, reset, group)
                    if filtering and self.body.objects is None:
                        from .posture_model import MODEL as POSTURE_MODEL

                        self.runtime["body"]["version"] = POSTURE_MODEL
                        self._body_fallback("body_filter_unavailable")
                    self.counts["body_actions"] += sum(
                        a.topic == "body.action" and a.rev == 1 for a in actions
                    )
                    events.extend(actions)
                except (ServiceError, OSError, RuntimeError, ValueError, cv2.error):
                    self._body_unavailable()
                self.cost["body_ms"] += (time.perf_counter() - start) * 1000
            rows.append(events)
        if self.failures:
            rows[0][:0] = [
                quality(samples[0].ms, name, reason, status="unavailable")
                for name, reason in self.failures.items()
            ]
            self.failures.clear()
        if self.plan.reductions > self.warned:
            self.warned = self.plan.reductions
            rows[0].append(
                quality(
                    samples[0].ms, "pyfeat", "batch_reduced", batch=self.plan.limit, status="warming_up"
                )
            )
        return rows

    def _many(self, sample, faces, gray, small, *, boxes=None):
        t, rgb = sample.ms, sample.value
        duplicate = (
            self.last_gray is not None
            and np.array_equal(self.prev_small, small)
            and np.array_equal(self.last_gray, gray)
        )
        cut = self.prev_small is not None and float(cv2.absdiff(self.prev_small, small).mean()) > 48
        self.last_gray, self.prev_small = gray, small
        self.counts["frames"] += 1
        if duplicate:
            self.counts["duplicates"] += 1
        alternatives = {}
        if boxes:
            meshes = [f for f in faces if f.mesh is not None]
            for mesh in meshes:
                matches = [
                    d for d in boxes if d.landmarks5 is not None and iou(mesh.box, d.box) >= 0.26
                ]
                if len(matches) != 1 or iou(mesh.box, matches[0].box) > 0.62:
                    continue
                if all(m is mesh or iou(m.box, matches[0].box) < 0.20 for m in meshes):
                    alternatives[id(mesh)] = matches[0]
        linked, lost, ambiguous = self.groups.assign(
            rgb, gray, faces, t, cut=cut, alternatives=alternatives
        )
        events = []
        if cut:
            events.append(quality(t, "scene", "scene_cut", status="gap"))
        if ambiguous:
            events.append(quality(t, "vision", "face_uncertain", status="ambiguous"))
        # A brief disappearance can end motion/body tracking even when SFace
        # subsequently verifies the same ID. Keep only its last position, and
        # only across unambiguous frames in the same shot.
        if cut or ambiguous:
            self.group_positions.clear()
        else:
            self.group_positions = {
                k: v for k, v in self.group_positions.items() if 0 <= t - v[0] <= RECOVERY_MS
            }
        if len(faces) > self.groups.MAX_VISIBLE:
            events.append(quality(t, "groups", "face_limit", status="ambiguous"))
        for key in sorted(lost):
            for topic in sorted(self.enabled):
                if topic == "state.expression" or (
                    topic.startswith("face.") and topic != "face.action"
                ):
                    events.append(
                        Draft(
                            topic,
                            t,
                            track=key,
                            source="tracker",
                            status="unavailable",
                            reason="face_lost",
                        )
                    )
        if not linked:
            if (
                not self.last_status
                or self.last_status[0] != "face_lost"
                or t - self.last_status[1] >= 180
            ):
                self.counts["face_lost"] += 1
                self.last_status = ("face_lost", t)
                if not ambiguous:
                    events.append(quality(t, "vision", "face_lost", status="unavailable"))
            return events, []
        self.counts["faces"] += 1  # coverage is per image, never per detection
        self.counts["detections"] += len(linked)
        self.last_status = ("ok", t)
        source = "pyfeat-2.8" if self.mode == "pyfeat" else "mediapipe-1"
        due = self.throttle.due(sample.us)
        frames = []
        for key, face, motion, first in linked:
            prior = self.group_positions.get(key)
            self.group_positions[key] = t, face.box
            resume = first and prior is not None and iou(prior[1], face.box) >= 0.32
            if first and prior is not None and not resume:
                # A re-identified person can move to a different shot/position.
                # Cut this run before the valid sample without overwriting it,
                # or interrupting other people who remained in the same shot.
                boundary = quality(t, "vision", "track_changed", status="gap")
                boundary.track = key
                events.append(boundary)
            frames.append(
                Frame(
                    t,
                    rgb,
                    gray,
                    source if face.mesh is not None else "yunet-2023mar",
                    key,
                    motion,
                    [],
                    face,
                    duplicate,
                    due or first,
                    restart=first,
                    resume_window=resume,
                )
            )
        return events, frames

    def _retry_face(self, rgb, gray, t):
        if (
            not self.retry_budget
            or self.retry_anchor is None
            or self.last_gray is None
            or self.last_gray.shape != gray.shape
            or not 0 < t - self.retry_anchor <= 320
            or self.selected is not None
            or self.focus
            or self.multiple
            or self.need_selection
        ):
            return None
        h, w = gray.shape
        x, y, bw, bh = self.tracked
        roi = np.s_[int(y * h) : int((y + bh) * h), int(x * w) : int((x + bw) * w)]
        if not gray[roi].size or cv2.absdiff(gray[roi], self.last_gray[roi]).mean() > 22:
            self.retry_budget = 0
            return None
        self.retry_budget -= 1
        self.counts["crop_retries"] += 1
        started = time.perf_counter()
        try:
            face = retry_landmarks(self.pool.mp, rgb, self.tracked, self.region)
        except (ValueError, RuntimeError, cv2.error):
            self.retry_budget = 0
            return None
        finally:
            self.cost["tracking_ms"] += (time.perf_counter() - started) * 1000
        if face is not None:
            self.counts["crop_recoveries"] += 1
        return face

    def _prepare(self, sample, faces, gray, small):
        t = sample.ms
        rgb = sample.value
        duplicate = (
            self.selected is None
            and self.last_gray is not None
            and np.array_equal(self.prev_small, small)
            and np.array_equal(self.last_gray, gray)
        )
        # Reverse shots often use the same background and the heads can
        # overlap. Notice a spatial change even at similar average brightness.
        change = float(cv2.absdiff(self.prev_small, small).mean()) if self.prev_small is not None else 0
        cut = change > 48
        if not cut and change >= 16 and self.tracked and not self.focus:
            shift = float(small.mean() - self.prev_small.mean())
            contrast = np.abs(small.astype(np.float32) - self.prev_small - shift).mean()
            overlap = max((iou(self.tracked, f.box) for f in faces), default=0)
            cut = contrast >= 15 and (overlap < 0.56 or contrast >= 22)
        # Only full-frame detections can grant a fresh retry budget. A crop
        # must never sustain a trajectory by itself or bridge a scene cut.
        recovered = None
        if change >= 16:
            self.retry_budget = 0
        elif not faces:
            recovered = self._retry_face(rgb, gray, t)
            if recovered is not None:
                faces = [recovered]
        self.last_gray = gray
        self.prev_small = small
        events = []
        if cut:
            events += self.missing(t, "scene_cut", "gap")
            events.append(quality(t, "scene", "scene_cut", status="gap"))
            self.new_track()
            self.need_selection = bool(self.focus or self.missed_selection)
        if (
            self.last_success is not None
            and abs(t - self.last_success) > RECOVERY_MS
            and not self.still
        ):
            self.new_track()
            self.need_selection = bool(self.focus or self.missed_selection)
        self.counts["frames"] += 1
        if duplicate:
            self.counts["duplicates"] += 1
        source = "pyfeat-2.8" if self.mode == "pyfeat" else "mediapipe-1"
        face = self._pick(faces, rgb, gray, t) if self.selected is not None else None
        prepared = None
        if not faces:
            if self.focus:
                self.need_selection = True
                self.focus.retry_at = 0
            return events + self.missing(t, "face_lost")
        if len(faces) > 1:
            events.append(quality(t, "attribution", "multiple_faces", status="ambiguous"))
        if self.focus and face is None:
            previous = None if self.need_selection else self.tracked
            face = self.focus.match(rgb, gray, faces, previous, t)
            if face is None:
                self.need_selection = True
                return events + self.missing(t, "face_lost")
            if self.tracked and iou(face.box, self.tracked) < 0.12:
                events += self.missing(t, "track_changed", "gap")
                self.new_track()
            self.need_selection = False
        elif not self.focus and not self.need_selection:
            face, continuous, prepared = self._automatic(faces, rgb, gray, t)
            if self.tracked and not continuous:
                events += self.missing(t, "track_changed", "gap")
                self.new_track()
            self.multiple = len(faces) > 1
        if self.need_selection:
            return events + self.missing(t, "select_face", "ambiguous", [f.box for f in faces])
        face = face or faces[0]
        if self.matcher and not duplicate and recovered is None:
            started = time.perf_counter()
            vector, replaced = self.matcher.sample(
                rgb, gray, face, self.track, t, locked=self.focus, people=self.people
            )
            if replaced:
                events += self.missing(t, "track_changed", "gap")
                events.append(quality(t, "scene", "track_changed", status="gap"))
                self.new_track()
                self.matcher.track = self.track
            if vector is not None:
                self.people.observe(self.track, t, vector, face=face, gray=gray)
            if self.matcher.reason:
                self.runtime["face_groups"] = {
                    "backend": "cpu",
                    "version": "sface-v1",
                    "reason": self.matcher.reason,
                }
            elif self.matcher.model:
                self.runtime["face_groups"] = getattr(
                    self.matcher.model, "info", {"backend": "cpu", "version": "sface-v1"}
                )
            self.cost["identity_ms"] += (time.perf_counter() - started) * 1000
        if recovered is None:
            stable = (
                self.mode != "pyfeat"
                and not self.still
                and face.mesh is not None
                and self.tracked is not None
                and self.last_success == self.retry_anchor
                and self.last_success is not None
                and 0 < t - self.last_success <= 200
                and iou(self.tracked, face.box) >= 0.65
            )
            self.retry_budget = 6 if stable else 0
            self.retry_anchor = t
        self.tracked = face.box
        self.last_success = t
        self.last_status = ("ok", t)
        self.counts["faces"] += 1
        due = self.throttle.due(sample.us)
        # Capture this track's Motion instance. A later scene cut in the same
        # batch starts a new instance without wiping the earlier frame's history.
        frame = Frame(
            t,
            rgb,
            gray,
            source,
            self.track,
            self.motion,
            events,
            face,
            duplicate,
            due,
            recropped=recovered is not None,
        )
        if prepared is not None:
            frame.detected = face
            self._attach(frame, prepared)
        return frame

    def _finish(self, f):
        t, rgb, gray, face = f.t, f.rgb, f.gray, f.face
        duplicate, due, prediction = f.duplicate, f.due, f.prediction
        events, source = f.events, f.source
        q = frame_quality(face.box, rgb.shape, face.pose, gray)

        def add(topic, data, missing=None):
            if topic in self.enabled or (
                topic == "face.expression" and "state.expression" in self.enabled
            ):
                events.append(
                    Draft(
                        topic,
                        t,
                        data,
                        track=f.track,
                        source=SOURCE.get(topic, source),
                        quality=q,
                        status="unavailable" if missing else "ok",
                        reason=missing,
                    )
                )

        add("face.box", dict(xywh=face.box, det_score=face.score, duplicate=duplicate))
        if face.mesh is not None and "face.mesh" in self.enabled:
            points = face.mesh.copy()
            points[:, :2] = np.clip(points[:, :2], 0, 1)
            add(
                "face.mesh",
                dict(points=np.round(points.astype(float), 5).tolist(), layout="mediapipe-478"),
            )
        if face.shape:
            add("face.shape", dict(weights=face.shape))
        if face.pose:
            add("face.pose", face.pose)
        if f.restart and not f.resume_window:
            if self.temporal:
                self.temporal.reset(f.track)
            if self.dynamics:
                self.dynamics.reset(f.track)
        if due and self.mode != "mediapipe":
            if prediction and q >= 0.19:
                pred, au = prediction
                if self.temporal:
                    start = time.perf_counter()
                    result = self.temporal.update(f.track, t, pred, au)
                    pred = {**pred, "temporal": result}
                    self.cost["conv16_ms"] += (time.perf_counter() - start) * 1000
                if self.dynamics:
                    start = time.perf_counter()
                    pred["dynamics"] = self.dynamics.update(f.track, t, f.observation)
                    self.cost["deep32_ms"] += (time.perf_counter() - start) * 1000
                add("face.expression", pred)
                add("face.au", au)
            else:
                reason = (
                    "low_quality"
                    if prediction
                    else "unmatched_face"
                    if self.classify
                    else "classifier_unavailable"
                )
                if self.temporal:
                    self.temporal.interrupt(f.track, t, reason)
                if self.dynamics:
                    self.dynamics.interrupt(f.track, t, reason)
                add("face.expression", {}, reason)
                add("face.au", {}, reason)
        if (
            "face.action" in self.enabled
            and not self.still
            and not duplicate
            and face.shape
            and not f.recropped
        ):
            ts = time.perf_counter()
            events.extend(f.motion.step(t, face, q, gray, f.track))
            self.cost["motion_ms"] += (time.perf_counter() - ts) * 1000
        return events
