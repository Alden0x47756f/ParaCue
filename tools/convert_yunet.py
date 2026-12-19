"""Build a non-executable, hash-pinned copy of the OpenCV YuNet graph for our CUDA path.
Only needed at build time. Source weights are unchanged. No network calls or Python pickle.
"""

from __future__ import annotations
import hashlib
import json
from pathlib import Path

import onnx
from onnx import numpy_helper
from safetensors.numpy import save

ROOT = Path(__file__).resolve().parents[1]
SOURCE_SHA = "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"


def convert(source):
    contents = source.read_bytes()
    if hashlib.sha256(contents).hexdigest() != SOURCE_SHA:
        raise ValueError("Unexpected YuNet 2023mar weights")
    g = onnx.load_model_from_string(contents).graph
    init = {item.name: numpy_helper.to_array(item) for item in g.initializer}
    weights = {}
    steps = []
    for op in g.node:
        opt = {a.name: onnx.helper.get_attribute_value(a) for a in op.attribute}
        k = op.op_type
        args = list(op.input)
        params = []
        if k == "Conv":
            assert opt["pads"][:2] == opt["pads"][2:]
            params = [opt["strides"], opt["pads"][:2], opt["dilations"], opt["group"]]
            weights.update({key: init[key] for key in args[1:]})
        elif k == "MaxPool":
            assert opt["kernel_shape"] == opt["strides"] == [2, 2] and not any(opt["pads"])
        elif k == "Resize":
            assert opt["nearest_mode"] == b"floor" and init[args[2]].tolist() == [
                1,
                1,
                2,
                2,
            ]
            args = args[:1]
        elif k == "Transpose":
            assert opt["perm"] == [0, 2, 3, 1]
        elif k == "Reshape":
            assert init[args[1]].tolist()[:2] == [1, -1]
            args = args[:1]
        elif k not in {"Add", "Relu", "Sigmoid"}:
            raise ValueError(k)
        steps.append([k, args, op.output[0], params])
    # Keep all three five-point heads for SFace. Reuse the same inference as the boxes.
    outputs = [o.name for o in g.output]
    assert outputs[9:] == ["kps_8", "kps_16", "kps_32"]
    needed = set(outputs)
    keep = []
    for step in reversed(steps):
        if step[2] in needed:
            keep.append(step)
            needed.update(step[1])
    graph = json.dumps([keep[::-1], outputs], separators=(",", ":"))
    return save({k: v for k, v in weights.items() if k in needed}, metadata={"yunet": graph})


if __name__ == "__main__":
    path = ROOT / "models/yunet.cuda.safetensors"
    blob = convert(ROOT / "models/yunet.onnx")
    sha = hashlib.sha256(blob).hexdigest()
    records = json.loads((ROOT / "models/manifest.json").read_bytes())["files"]
    known = next((r for r in records if r["name"] == path.name), None)
    if known and known["sha256"] != sha:
        raise ValueError("Generated model digest differs from manifest")
    path.write_bytes(blob)
    print(sha)
