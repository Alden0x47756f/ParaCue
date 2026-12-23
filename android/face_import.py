"""Prepare the ONNX graph and copy instructions for a user-owned Py-Feat v2.8 checkpoint."""

import hashlib
import json
import struct
from pathlib import Path

import numpy as np
import onnx
from onnx import helper, numpy_helper

# Only preprocessing constants may be embedded. Each learned tensor must be
# read from a verified checkpoint on the device, even if stored transposed.
CONSTANTS = {"kernel", "mean", "std", "onnx::MatMul_1347"}


def generate(export: Path, checkpoint: Path, target: Path):
    data = checkpoint.read_bytes()
    header_size = int.from_bytes(data[:8], "little")
    meta = json.loads(data[8 : 8 + header_size])
    start = 8 + header_size
    if (
        hashlib.sha256(data).hexdigest()
        != "e8bf7fe0a1a3d0612dc01213a3151d0a2fe40b4784881aab94000c4bb287992e"
    ):
        raise ValueError("Expected Py-Feat v2.8")

    def array(key):
        info = meta[key]
        off, end = info["data_offsets"]
        return np.frombuffer(data, "<f4", (end - off) // 4, start + off).reshape(
            info["shape"]
        )

    lookup = {}
    for key, info in meta.items():
        if info.get("dtype") != "F32":
            continue
        value = array(key)
        lookup[hashlib.sha256(value).digest()] = (key, 0)
        if value.ndim == 2:
            lookup[hashlib.sha256(value.T.tobytes()).digest()] = (key, value.shape[1])

    model = onnx.load(export)
    graph = model.graph
    # Undo the exporter's Conv + BN folding. Keep the original convolution,
    # scale, bias and running statistics so importing only copies FP32 bytes.
    nodes = list(graph.node)
    del graph.node[:]
    folded = set()
    for node in nodes:
        if not (node.op_type == "Conv" and node.name.startswith("/afg/heads.")):
            graph.node.append(node)
            continue
        head = node.name.split("/")[2]
        base = f"afg.{head}."
        names = [
            base + "0.weight",
            *(
                base + "1." + k
                for k in ("weight", "bias", "running_mean", "running_var")
            ),
        ]
        for name in names:
            graph.initializer.append(numpy_helper.from_array(array(name), name))
        folded.update(node.input[1:])
        del node.input[1:]
        node.input.append(names[0])
        output = node.output[0]
        node.output[0] += "_raw"
        graph.node.append(node)
        graph.node.append(
            helper.make_node(
                "BatchNormalization",
                [node.output[0], *names[1:]],
                [output],
                name=base + "bn",
                epsilon=1e-5,
            )
        )
    if len(folded) != 40:
        raise ValueError("Unexpected head topology")
    for item in list(graph.initializer):
        if item.name in folded:
            graph.initializer.remove(item)
    onnx.checker.check_model(model, full_check=True)
    raw = model.SerializeToString()
    cursor = 0
    with target.open("wb") as out:
        out.write(
            struct.pack(">I", len(data))
            + hashlib.sha256(data).digest()
            + hashlib.sha256(raw).digest()
        )
        for tensor in graph.initializer:
            if tensor.name in CONSTANTS:
                continue
            value = tensor.raw_data
            key, width = lookup[hashlib.sha256(value).digest()]
            encoded = tensor.SerializeToString()
            at = raw.index(encoded, cursor) + encoded.index(value)
            off = start + meta[key]["data_offsets"][0]
            out.write(struct.pack(">I", at - cursor))
            out.write(raw[cursor:at])
            out.write(struct.pack(">III", off, len(value), width))
            cursor = at + len(value)
        out.write(struct.pack(">I", len(raw) - cursor))
        out.write(raw[cursor:])
        out.write(struct.pack(">I", 0))
    if target.stat().st_size > 1024 * 1024:
        raise ValueError("Unexpected graph size")
    return hashlib.sha256(raw).hexdigest()
