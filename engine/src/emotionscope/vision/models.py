"""Lazy, offline model adapters. One worker owns each adapter at a time."""

from __future__ import annotations

from dataclasses import dataclass, replace
from math import atan2, degrees

import cv2
import numpy as np

from ..contracts import ServiceError

cv2.setNumThreads(2)
cv2.ocl.setUseOpenCL(False)


def bounds(points):
    left, top = points[:, :2].min(axis=0).clip(0, 1)
    right, bottom = points[:, :2].max(axis=0).clip(0, 1)
    return [float(left), float(top), float(right - left), float(bottom - top)]


def iou(a, b):
    left, top = max(a[0], b[0]), max(a[1], b[1])
    right = min(a[0] + a[2], b[0] + b[2])
    bottom = min(a[1] + a[3], b[1] + b[3])
    intersection = max(0, right - left) * max(0, bottom - top)
    return intersection / max(1e-6, a[2] * a[3] + b[2] * b[3] - intersection)


def pose(matrix):
    # MediaPipe axes are x to the right, y up, z towards the viewer.
    r = matrix[:3, :3]
    return dict(
        yaw_deg=round(degrees(atan2(r[0, 2], r[2, 2])), 3),
        pitch_deg=round(degrees(atan2(r[1, 2], np.hypot(r[0, 2], r[2, 2]))), 3),
        roll_deg=round(-degrees(atan2(r[1, 0], r[0, 0])), 3),
    )


def num(x):
    return round(float(x), 6)


@dataclass(slots=True)
class Face:
    box: list[float]
    score: float | None = None
    mesh: np.ndarray | None = None
    shape: dict | None = None
    pose: dict | None = None
    landmarks5: np.ndarray | None = None


@dataclass(frozen=True, slots=True)
class FaceCrop:
    """Detection uses integer pixel edges. All later work uses full-frame coordinates."""

    left: int
    top: int
    right: int
    bottom: int
    width: int
    height: int

    @classmethod
    def for_frame(cls, image, region):
        h, w = image.shape[:2]
        x, y, bw, bh = region
        left, top = min(w - 1, round(x * w)), min(h - 1, round(y * h))
        right = min(w, max(left + 1, round((x + bw) * w)))
        bottom = min(h, max(top + 1, round((y + bh) * h)))
        return cls(left, top, right, bottom, w, h)

    def view(self, image):
        return image[self.top : self.bottom, self.left : self.right]

    def restore(self, face):
        sx, sy = (self.right - self.left) / self.width, (self.bottom - self.top) / self.height
        x, y = self.left / self.width, self.top / self.height
        left, top, w, h = face.box

        def points(source):
            if source is None:
                return None
            result = source.copy()
            result[:, 0] = x + source[:, 0] * sx
            result[:, 1] = y + source[:, 1] * sy
            if result.shape[1] == 3:
                result[:, 2] *= sx  # MediaPipe depth is expressed in image widths.
            return result

        return replace(
            face,
            box=[x + left * sx, y + top * sy, w * sx, h * sy],
            mesh=points(face.mesh),
            landmarks5=points(face.landmarks5),
        )


def retry_landmarks(detector, rgb, previous, region=None):
    """Re-detect in an expanded face ROI, keeping only an unambiguous match."""
    h, w = rgb.shape[:2]
    x, y, bw, bh = previous
    side = round(2 * max(w * bw, h * bh))
    if side < 64:
        return None
    area = FaceCrop.for_frame(rgb, region) if region else FaceCrop(0, 0, w, h, w, h)
    left = max(area.left, min(area.right - side, round((x + bw / 2) * w - side / 2)))
    top = max(area.top, min(area.bottom - side, round((y + bh / 2) * h - side / 2)))
    crop = rgb[top : min(area.bottom, top + side), left : min(area.right, left + side)]
    ch, cw = crop.shape[:2]
    if (ch, cw) == (area.bottom - area.top, area.right - area.left):
        return None
    found = detector.detect(crop)
    if len(found) != 1 or found[0].mesh is None:
        return None
    face = FaceCrop(left, top, left + cw, top + ch, w, h).restore(found[0])
    box = bounds(face.mesh)
    if iou(previous, box) < 0.6:
        return None
    # The crop has different camera intrinsics. Its rotation estimate can
    # jump several degrees even for a static head.
    return replace(face, box=box, pose=None)


def frame_quality(box, dim, pose_deg, gray):
    h, w = dim[:2]
    x, y, bw, bh = box
    crop = gray[int(y * h) : int((y + bh) * h), int(x * w) : int((x + bw) * w)]
    if not crop.size:
        return 0.0
    area = min(1, min(bw * w, bh * h) / 100)
    # Quality describes visibility. It is not a classifier confidence.
    clarity = min(1, float(cv2.Laplacian(cv2.resize(crop, (96, 96)), cv2.CV_32F).var()) / 100)
    brightness = min(1, (128 - abs(float(crop.mean()) - 128)) / 65)
    angle = min(1, max(0, (80 - abs((pose_deg or {}).get("yaw_deg", 0))) / 45))
    edge = 0.7 if min(x, y, 1 - x - bw, 1 - y - bh) < 0.003 else 1.0
    return num(max(0, min(1, area * edge * angle * brightness * (0.5 + 0.5 * clarity))))


class Landmark:
    def __init__(self, registry, gpu=False):
        import mediapipe as mp

        if mp.__version__ != "0.10.21":
            raise ServiceError(
                "RUNTIME_VERSION", "关键点运行库版本未经本地模式验证，请恢复随包文件。", 409
            )
        self.mp = mp
        task = registry.get("face_landmarker.task")
        self.device = "cpu"
        self.reason = None
        buf = task.read_bytes()
        opts = mp.tasks.vision.FaceLandmarkerOptions(
            base_options=mp.tasks.BaseOptions(model_asset_buffer=buf),
            num_faces=4,
            min_face_detection_confidence=0.5,
            min_face_presence_confidence=0.5,
            output_facial_transformation_matrixes=True,
            output_face_blendshapes=True,
        )
        if gpu:
            opts.base_options.delegate = mp.tasks.BaseOptions.Delegate.GPU
            try:
                self.model = mp.tasks.vision.FaceLandmarker.create_from_options(opts)
                self.device = "gpu"
                return
            except NotImplementedError:
                self.reason = "mediapipe_gpu_unsupported"
            except (ValueError, RuntimeError, OSError):
                self.reason = "gpu_init_failed"
            opts.base_options.delegate = mp.tasks.BaseOptions.Delegate.CPU
        self.model = mp.tasks.vision.FaceLandmarker.create_from_options(opts)

    def detect(self, arr):
        image = self.mp.Image(image_format=self.mp.ImageFormat.SRGB, data=np.ascontiguousarray(arr))
        result = self.model.detect(image)
        faces = []
        for i, points in enumerate(result.face_landmarks):
            mesh = np.array([[p.x, p.y, p.z] for p in points], np.float32)
            box = bounds(mesh)
            if min(box[2:]) <= 0 or not np.isfinite(mesh).all():
                continue
            shapes = {s.category_name: num(s.score) for s in result.face_blendshapes[i]}
            faces.append(Face(box, None, mesh, shapes, pose(result.facial_transformation_matrixes[i])))
        return faces

    def close(self):
        self.model.close()


class YuNet:
    device = "cpu"

    def detect_many(self, frames):
        return [self.detect(frame) for frame in frames]

    def __init__(self, registry):
        # Read the graph from bytes to support non-ASCII portable paths.
        buf = np.frombuffer(registry.get("yunet.onnx").read_bytes(), dtype=np.uint8)
        self.model = cv2.FaceDetectorYN.create(
            "onnx", buf, np.zeros(0, dtype=np.uint8), (320, 320), 0.75, 0.3, 500
        )

    def detect(self, arr):
        h, w = arr.shape[:2]
        scale = min(1.0, 720 / max(h, w))
        size = (max(32, round(w * scale)), max(32, round(h * scale)))
        src = cv2.cvtColor(cv2.resize(arr, size) if size != (w, h) else arr, cv2.COLOR_RGB2BGR)
        self.model.setInputSize(size)
        _, results = self.model.detect(src)
        if results is None:
            return []
        faces = []
        for row in results[:8]:
            x, y, bw, bh = map(float, row[:4])
            x0, y0 = max(0, x / size[0]), max(0, y / size[1])
            box = [x0, y0, min(1, (x + bw) / size[0]) - x0, min(1, (y + bh) / size[1]) - y0]
            if min(box[2:]) > 0:
                landmarks = row[4:14].reshape(5, 2) / np.array(size, np.float32)
                faces.append(Face(box, num(row[-1]), landmarks5=landmarks))
        return faces


def crop_face(arr, box):
    h, w = arr.shape[:2]
    x, y, bw, bh = box
    # Preserve off-frame margins. Match the 1.2x 256px Py-Feat training chip.
    x0, y0, x1, y1 = (
        round(w * (x - 0.1 * bw)),
        round(h * (y - 0.1 * bh)),
        round(w * (x + 1.1 * bw)),
        round(h * (y + 1.1 * bh)),
    )
    r = np.arange(256, dtype=np.float32) + 0.5
    gx = (x0 + (x1 - x0) * r / 256) * w / max(w - 1, 1) - 0.5
    gy = (y0 + (y1 - y0) * r / 256) * h / max(h - 1, 1) - 0.5
    u, v = np.meshgrid(gx, gy)
    chip = cv2.remap(arr, u, v, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
    return chip, (x0 / w, y0 / h, (x1 - x0) / w, (y1 - y0) / h)


class ExpressionModel:
    def __init__(self, registry, backend):
        import torch
        from feat.multitask.inference import MultitaskModel
        from feat.utils import MP_BLENDSHAPE_NAMES

        self.torch = torch
        self.names = MP_BLENDSHAPE_NAMES
        self.weights = registry.get("face_multitask_v28.safetensors")
        self.factory = MultitaskModel
        self.reason = None
        self.device = "cpu"
        if backend == "auto":
            try:
                if torch.cuda.is_available():
                    self.device = "cuda"
                    if torch.cuda.mem_get_info()[0] < 512 * 1024 * 1024:
                        self.device = "cpu"
                        self.reason = "cuda_memory_low"
                else:
                    self.reason = "cuda_unavailable"
            except (RuntimeError, OSError):
                self.reason = "cuda_init_failed"
                self.device = "cpu"
        try:
            self.load()
        except (RuntimeError, OSError, MemoryError) as exc:
            if self.device == "cpu":
                raise
            self.fallback(exc)

    def load(self):
        # Four OpenMP threads busy-waited across 100 ms gaps between frames on Windows.
        self.cpu_threads = 1 if self.device == "cuda" else 4
        self.torch.set_num_threads(self.cpu_threads)
        if self.device == "cuda":
            self.torch.backends.cudnn.allow_tf32 = False
        self.model = self.factory(device=self.device, weights_path=str(self.weights), amp=False)

    def runtime(self):
        info = {
            "backend": self.device,
            "reason": self.reason,
            "version": "2.8",
            "cpu_threads": self.cpu_threads,
        }
        if self.device == "cuda":
            info.update(gpu=self.torch.cuda.get_device_name(), cuda=self.torch.version.cuda)
        return info

    def fallback(self, exc):
        from .batching import is_oom

        self.to_cpu("cuda_oom" if is_oom(exc) else "cuda_failed")

    def to_cpu(self, reason):
        self.reason = reason
        self.device = "cpu"
        self.model = None
        try:
            self.torch.cuda.empty_cache()
        except (RuntimeError, OSError):
            pass
        self.load()

    def infer(self, arr, face):
        try:
            return self.infer_many([(arr, face)])[0]
        except (RuntimeError, OSError, MemoryError) as exc:
            if self.device != "cuda":
                raise
            self.fallback(exc)
        return self.infer_many([(arr, face)])[0]

    def infer_many(self, pairs):
        chips, crops = zip(*(crop_face(arr, face.box) for arr, face in pairs))
        inputs = self.torch.from_numpy(np.stack(chips)).permute(0, 3, 1, 2)
        if self.device == "cuda":
            inputs = inputs.cuda()
        result = self.model(inputs.float().div_(255))
        return [self._decode(result, i, face, crops[i]) for i, (_, face) in enumerate(pairs)]

    def infer_context(self, pairs):
        """Tap the already-computed classifier layer only for this successful batch."""
        from .dynamics import observation

        values = []

        def collect(_module, _inputs, result):
            values.append(result.detach())

        layer = getattr(getattr(self.model, "model", None), "unified", None)
        if layer is None:
            return [(*row, None) for row in self.infer_many(pairs)]
        # A failed GPU slice may get split or retried on the CPU. Do not keep
        # stale hooks or tensors on the shared classifier between attempts.
        with layer.register_forward_hook(collect):
            results = self.infer_many(pairs)
        if len(values) != 1 or tuple(values[0].shape) != (len(results), 1024):
            return [(*row, None) for row in results]
        latent = values[0].float().cpu().numpy()
        return [
            (expr, au, geom, observation(expr, au, geom.shape, geom.pose, latent[i]))
            for i, (expr, au, geom) in enumerate(results)
        ]

    def _decode(self, result, i, face, crop):
        scores = {
            ("angry" if name == "Anger" else name.lower()): num(s)
            for name, s in zip(result.emotion_names, result.emotion[i])
        }
        expression = dict(
            top=max(scores, key=scores.get),
            scores=scores,
            valence=num(np.clip(result.valence[i], -1, 1)),
            arousal=num(np.clip(result.arousal[i], -1, 1)),
        )
        au = dict(
            values={name: num(v) for name, v in zip(result.au_names, result.au[i])}, scale="probability"
        )
        x, y, w, h = crop
        mesh = result.mesh478[i].copy()
        mesh[:, 0] = x + mesh[:, 0] * w
        mesh[:, 1] = y + mesh[:, 1] * h
        mesh[:, 2] *= w
        yaw, pitch, roll = map(float, np.degrees(result.pose[i, :3]))
        geom = Face(
            face.box,
            face.score,
            mesh,
            {name: num(s) for name, s in zip(self.names, result.blendshapes[i])},
            dict(yaw_deg=num(yaw), pitch_deg=num(pitch), roll_deg=num(roll)),
        )
        return expression, au, geom


class Pool:
    """Single-owner persistent weights. Never carry temporal state between sessions."""

    def __init__(self, registry):
        self.registry = registry
        self.mp = self.yunet = self.cuda_yunet = self.expr = self.speech = self.vad = None
        self.policy = None
        self.devices = None
        self.mp_gpu = self.sface_gpu = False
        self.body = None
        self.held = None

    def prepare(self, request):
        from ..contracts import wants_gpu

        # Cached weights must never cross a change of execution policy.
        devices = tuple(
            wants_gpu(request, k) for k in (*type(request.devices).model_fields, "sensevoice")
        )
        if self.devices is not None and devices != self.devices:
            self.release()
        self.devices = devices
        self.mp_gpu = wants_gpu(request, "mediapipe")
        self.sface_gpu = wants_gpu(request, "sface")

    def landmarker(self):
        if self.mp is None:
            self.mp = Landmark(self.registry, self.mp_gpu)
        return self.mp

    def body_landmarker(self):
        if self.body is None:
            from .body import Landmarks

            self.body = Landmarks(self.registry)
        return self.body

    def held_objects(self):
        if self.held is None:
            from .posture_objects import HeldObjects

            self.held = HeldObjects(self.registry)
        return self.held

    def detector(self):
        if self.yunet is None:
            self.yunet = YuNet(self.registry)
        return self.yunet

    def gpu_detector(self):
        if self.cuda_yunet is None:
            from .cuda_yunet import CudaYuNet

            self.cuda_yunet = CudaYuNet(self.registry)
        return self.cuda_yunet

    def classifier(self, backend):
        if self.expr is None or backend != self.policy or (backend == "auto" and self.expr.reason):
            self.cuda_yunet = self.expr = None
            self.expr = ExpressionModel(self.registry, backend)
            self.policy = backend
        return self.expr

    def release(self):
        import sys

        if self.mp is not None:
            self.mp.close()
        if self.body is not None:
            self.body.close()
            self.body = None
        if self.held is not None:
            self.held.close()
            self.held = None
        self.mp = self.yunet = self.cuda_yunet = self.expr = self.speech = self.vad = None
        if "torch" in sys.modules:
            import torch

            if torch.cuda.is_initialized():
                torch.cuda.empty_cache()
