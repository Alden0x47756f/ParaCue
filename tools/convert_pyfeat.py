"""Export ParaCue's Py-Feat v2.8 outputs for one face. Requires onnx==1.17.0."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import onnx
import onnxruntime as ort
import torch
from torchvision.transforms.v2.functional import resize

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine/vendor"))
sys.path.insert(0, str(ROOT / "engine/src"))

from feat.multitask.inference import MultitaskModel
from feat.utils import MP_BLENDSHAPE_NAMES

DEFAULT = ROOT / "out/pyfeat-android/pyfeat-v28.onnx"
SOURCE = ROOT / "models/face_multitask_v28.safetensors"
OUTPUTS = ("emotion", "au", "va", "pose", "mesh478", "blendshapes", "unified")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def reference():
    manifest = json.loads((ROOT / "models/manifest.json").read_bytes())
    expected = next(f["sha256"] for f in manifest["files"] if f["name"] == SOURCE.name)
    if digest(SOURCE) != expected:
        raise ValueError("Unexpected Py-Feat checkpoint")
    return MultitaskModel(device="cpu", weights_path=str(SOURCE), amp=False)


class FaceGraph(torch.nn.Module):
    def __init__(self, ref):
        super().__init__()
        self.net = ref.model
        cfg = ref.cfg
        if not (cfg.drop_mefl and cfg.use_head_v3 and not cfg.emotion_use_au_prob):
            raise ValueError("Expected the v2.8 head layout")
        # Bilinear antialiasing is separable. Sample the exact 1D kernel on
        # unit impulses once, avoiding an unsupported aten::_upsample_*_aa.
        kernel = resize(torch.eye(256)[None], [256, 224], antialias=True)[0]
        self.register_buffer("kernel", kernel)
        self.register_buffer("mean", ref._mean)
        self.register_buffer("std", ref._std)

    def forward(self, rgb):
        x = rgb.permute(0, 3, 1, 2).float() / 255
        x = self.kernel.T @ (x @ self.kernel)
        m = self.net
        features = m.backbone((x - self.mean) / self.std)[-1]
        projected = m.proj(features)
        mesh = m.lmk(projected)
        _, nodes = m.afg(projected)
        au = m.sc(m.fgg(nodes))
        unified = m.unified(features, mesh)
        head = m.emotion(unified)
        return (
            head["emotion_logits"].softmax(dim=-1),
            au,
            head["va"],
            m.pose(projected),
            mesh,
            m.blendshape(projected, mesh),
            unified,
        )


def original(ref, rgb):
    latent = []
    with ref.model.unified.register_forward_hook(
        lambda m, args, y: latent.append(y.numpy())
    ):
        result = ref(torch.from_numpy(rgb).permute(0, 3, 1, 2).float() / 255)
    return (
        result.emotion,
        result.au,
        np.stack([result.valence, result.arousal], axis=1),
        result.pose,
        result.mesh478,
        result.blendshapes,
        latent[0],
    )


def session(path, threads=4):
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = threads
    opts.inter_op_num_threads = 1
    return ort.InferenceSession(str(path), opts, providers=["CPUExecutionProvider"])


def export(dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    ref = reference()
    sample = np.random.default_rng(42).integers(
        256, size=(1, 256, 256, 3), dtype=np.uint8
    )
    graph = FaceGraph(ref).eval()
    torch.onnx.export(
        graph,
        torch.from_numpy(sample),
        str(dest),
        dynamo=False,
        opset_version=17,
        input_names=["rgb"],
        output_names=list(OUTPUTS),
        external_data=False,
    )
    model = onnx.load(dest)
    if any(n.domain not in ("", "ai.onnx") for n in model.graph.node):
        raise ValueError("Unexpected custom operator")
    labels = {
        "emotion": list(ref.emotion_names),
        "au": list(ref.au_names),
        "va": ["valence", "arousal"],
        "blendshapes": list(MP_BLENDSHAPE_NAMES),
        "pose": ["yaw_rad", "pitch_rad", "roll_rad", "tx", "ty", "tz"],
    }
    onnx.helper.set_model_props(
        model,
        {
            "labels": json.dumps(labels),
            "source_sha256": digest(SOURCE),
            "input": "RGB uint8 NHWC, one 1.2x expanded 256x256 face chip",
            "license": "Noncommercial research. See models/py-feat.LICENSE before use or sharing.",
        },
    )
    onnx.checker.check_model(model, full_check=True)
    onnx.save(model, dest)
    runtime = session(dest)
    expected = original(ref, sample)
    values = runtime.run(list(OUTPUTS), {"rgb": sample})
    for name, a, b in zip(OUTPUTS, expected, values, strict=True):
        print(name, b.shape, float(np.abs(a - b).max()))
        np.testing.assert_allclose(a, b, atol=1e-4, rtol=1e-4, equal_nan=False)
    # Fixed synthetic chip followed by the seven original PyTorch tensors.
    # This fixture contains no camera frames or research dataset samples.
    with dest.with_suffix(".probe").open("wb") as stream:
        stream.write(sample.tobytes())
        for array in expected:
            stream.write(array.astype("<f4").tobytes())
    manifest = {
        "file": dest.name,
        "bytes": dest.stat().st_size,
        "sha256": digest(dest),
        "source_sha256": digest(SOURCE),
        "opset": model.opset_import[0].version,
        "input": {"rgb": {"dtype": "uint8", "shape": list(sample.shape)}},
        "outputs_float32": {
            k: list(v.shape) for k, v in zip(OUTPUTS, values, strict=True)
        },
        "labels": labels,
        "operators": sorted({n.op_type for n in model.graph.node}),
        "versions": {
            "torch": torch.__version__,
            "onnx": onnx.__version__,
            "ort": ort.__version__,
        },
    }
    dest.with_suffix(".json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf8"
    )
    print(dest, manifest["sha256"], manifest["operators"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT)
    torch.set_num_threads(4)
    export(parser.parse_args().output)
