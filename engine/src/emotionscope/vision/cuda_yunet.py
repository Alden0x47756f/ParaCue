"""CUDA YuNet, using the verified OpenCV weights and Torch already shipped for Py-Feat."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from functools import partial

import cv2
import numpy as np

from .models import Face, num


def _op(torch, kind, options):
    f = torch.nn.functional
    if kind == "Conv":
        stride, padding, dilation, groups = options
        return partial(f.conv2d, stride=stride, padding=padding, dilation=dilation, groups=groups)
    return {
        "Relu": torch.relu,
        "Add": torch.add,
        "Sigmoid": torch.sigmoid,
        "MaxPool": partial(f.max_pool2d, kernel_size=2),
        "Resize": partial(f.interpolate, scale_factor=2, mode="nearest"),
        "Transpose": lambda x: x.permute(0, 2, 3, 1),
        "Reshape": lambda x: x.reshape(x.shape[0], -1, x.shape[-1]),
    }[kind]


class CudaYuNet:
    device = "cuda"

    def __init__(self, registry):
        import torch
        from safetensors import safe_open

        self.torch = torch
        path = registry.get("yunet.cuda.safetensors")
        with safe_open(str(path), framework="pt", device="cpu") as reader:
            ops, self.outputs = json.loads(reader.metadata()["yunet"])
            self.weights = {}
            for key in reader.keys():
                tensor = reader.get_tensor(key).cuda()
                if tensor.ndim == 4:
                    tensor = tensor.contiguous(memory_format=torch.channels_last)
                self.weights[key] = tensor
        # Release intermediate activations after their last use. At 64 frames they
        # otherwise consume far more memory than the weights themselves.
        uses = Counter(k for _, args, _, _ in ops for k in args)
        self.ops = []
        for kind, args, name, options in ops:
            drop = []
            for key in args:
                uses[key] -= 1
                if not uses[key] and key not in self.weights and key not in self.outputs:
                    drop.append(key)
            self.ops.append((_op(torch, kind, options), args, name, drop))

    @staticmethod
    def size(frame):
        h, w = frame.shape[:2]
        scale = min(1.0, 720 / max(h, w))
        return max(32, round(w * scale)), max(32, round(h * scale))

    def detect(self, frame):
        return self.detect_many([frame])[0]

    def detect_many(self, frames):
        groups = defaultdict(list)
        for i, frame in enumerate(frames):
            groups[self.size(frame)].append(i)
        answers = [None] * len(frames)
        for size, indices in groups.items():
            images = [
                frames[i] if frames[i].shape[:2] == size[::-1] else cv2.resize(frames[i], size)
                for i in indices
            ]
            with self.torch.inference_mode():
                outputs = self._run(images, *size)
            for i, row in zip(indices, self._decode(outputs, len(indices), *size), strict=True):
                answers[i] = row
        return answers

    def _run(self, images, w, h):
        torch = self.torch
        # Upload uint8 only, then perform BGR conversion and padding on the device.
        src = torch.from_numpy(np.stack(images)).cuda().flip(-1).permute(0, 3, 1, 2).float()
        values = self.weights.copy()
        values["input"] = torch.nn.functional.pad(src, (0, -w % 32, 0, -h % 32))
        for fn, keys, out, drop in self.ops:
            values[out] = fn(*(values[k] for k in keys))
            for key in drop:
                del values[key]
        # A single download for all three strides and the full batch.
        tensors = [values[k] for k in self.outputs]
        flat = torch.cat([t.reshape(-1) for t in tensors]).cpu().numpy()
        start = 0
        outputs = []
        for t in tensors:
            outputs.append(flat[start : start + t.numel()].reshape(t.shape))
            start += t.numel()
        return outputs

    @staticmethod
    def _decode(outputs, n, w, h):
        candidates = [[] for _ in range(n)]
        for j, stride in enumerate((8, 16, 32)):
            columns = (w + 31) // 32 * 32 // stride
            scores = np.sqrt(np.clip(outputs[j], 0, 1) * np.clip(outputs[j + 3], 0, 1))
            for b, i, _ in zip(*np.where(scores >= 0.75)):
                dx, dy, lw, lh = outputs[j + 6][b, i]
                bw, bh = np.exp([lw, lh]) * stride
                x = (i % columns + dx) * stride - bw / 2
                y = (i // columns + dy) * stride - bh / 2
                if np.isfinite([x, y, bw, bh]).all():
                    points = outputs[j + 9][b, i].reshape(5, 2) + np.array(
                        [i % columns, i // columns], np.float32
                    )
                    points *= np.array([stride / w, stride / h], np.float32)
                    candidates[b].append(([x, y, bw, bh], float(scores[b, i, 0]), points))
        for matches in candidates:
            if not matches:
                yield []
                continue
            keep = cv2.dnn.NMSBoxes(
                [list(map(int, box)) for box, _, _ in matches],
                [v for _, v, _ in matches],
                0.75,
                0.3,
                top_k=500,
            )
            faces = []
            for index in np.asarray(keep).ravel()[:8]:
                (x, y, bw, bh), score, points = matches[index]
                left, top = max(0.0, float(x) / w), max(0.0, float(y) / h)
                box = [left, top, min(1.0, float(x + bw) / w) - left, min(1.0, float(y + bh) / h) - top]
                if min(box[2:]) > 0:
                    faces.append(Face(box, num(score), landmarks5=points))
            yield faces
