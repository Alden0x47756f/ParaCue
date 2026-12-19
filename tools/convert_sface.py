"""Build the CUDA-friendly SFace graph offline using onnx 1.17.0.

The original QLinearConv kernels are CPU-only in this Windows ORT build.
Keep the pinned quantized parameters, zero points and activation rounding.
Put Conv, MatMul, Add and Mul between explicit dequantize/quantize nodes,
so CUDA can execute the math without per-layer host roundtrips.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import onnx
from onnx import helper

ROOT = Path(__file__).resolve().parents[1]
SOURCE_SHA = "2b0e941e6f16cc048c20aee0c8e31f569118f65d702914540f7bfdc14048d78a"


def convert(source):
    contents = source.read_bytes()
    if hashlib.sha256(contents).hexdigest() != SOURCE_SHA:
        raise ValueError("Unexpected SFace source")
    model = onnx.load_model_from_string(contents)
    graph = model.graph
    nodes = []
    for node in graph.node:
        if not node.op_type.startswith("QLinear"):
            nodes.append(node)
            continue
        kind = node.op_type[7:]
        assert kind in {"Conv", "MatMul", "Add", "Mul"} and len(node.input) == 8
        out = node.output[0]
        left, right, result = (out + s for s in ("_a", "_b", "_result"))
        nodes.append(helper.make_node("DequantizeLinear", node.input[:3], [left]))
        nodes.append(helper.make_node("DequantizeLinear", node.input[3:6], [right]))
        operation = helper.make_node(kind, [left, right], [result])
        operation.attribute.extend(node.attribute)
        nodes.append(operation)
        nodes.append(helper.make_node("QuantizeLinear", [result, *node.input[6:]], [out]))
    del graph.node[:]
    graph.node.extend(nodes)
    onnx.checker.check_model(model)
    return model.SerializeToString(deterministic=True)


if __name__ == "__main__":
    folder = ROOT / "models"
    data = convert(folder / "sface.int8.onnx")
    digest = hashlib.sha256(data).hexdigest()
    rows = json.loads((folder / "manifest.json").read_bytes())["files"]
    dest = folder / "sface.cuda.onnx"
    if next(row for row in rows if row["name"] == dest.name)["sha256"] != digest:
        raise ValueError("Generated SFace digest differs from manifest")
    dest.write_bytes(data)
    print(digest)
