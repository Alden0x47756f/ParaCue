"""Build mobile assets without changing desktop models."""

import hashlib
import json
import struct
from pathlib import Path

import numpy as np
import onnx
from safetensors.numpy import load_file

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "out/android/models"
FACE = ROOT / "out/pyfeat-android/pyfeat-v28.onnx"
AUDIO = (
    "silero_vad.onnx",
    "campplus.zh_en.onnx",
    "pyannote.segmentation.onnx",
    "sensevoice.int8.onnx",
    "tokens.txt",
)


def multimodal(manifest):
    from emotionscope.analysis import valence
    from emotionscope.vision import dynamics

    for name in AUDIO:
        check(
            ROOT / "models" / name,
            next(x["sha256"] for x in manifest if x["name"] == name),
        )
    check(dynamics.CHECKPOINT, dynamics.SHA256)
    check(valence.CHECKPOINT, valence.SHA256)
    model = onnx.load(ROOT / "models" / "sensevoice.int8.onnx")
    meta = {v.key: v.value for v in model.metadata_props}
    assert [
        meta[x]
        for x in ("lfr_window_size", "lfr_window_shift", "lang_auto", "with_itn")
    ] == ["7", "6", "0", "14"]
    with (OUT / "speech.bin").open("wb") as f:
        for name in ["neg_mean", "inv_stddev"]:
            array = np.fromstring(meta[name], sep=",", dtype="<f4")
            assert array.size == 560
            f.write(array.tobytes())
    with (OUT / "deep32.bin").open("wb") as f:
        for name, values in sorted(dynamics.weights().items()):
            f.write(
                struct.pack("<ii", len(name), values.size)
                + name.encode()
                + np.asarray(values, dtype="<f4").tobytes()
            )
    models, lexicon = valence.weights()
    with (OUT / "valence.bin").open("wb") as f:

        def words(items):
            f.write(struct.pack("<i", len(items)))
            for word in items:
                data = word.encode()
                f.write(struct.pack("<i", len(data)) + data)

        for items in valence.CUES:
            words(sorted(items))
        words(sorted(lexicon["vocab"], key=lexicon["vocab"].get))
        f.write(np.asarray(lexicon["idf"], dtype="<f8").tobytes())
        for name in ("V0", "V1", "A", "T", "AT"):
            for key in ("center", "scale", "w", "b"):
                f.write(np.asarray(models[name][key], dtype="<f8").tobytes())


def check(path, sha):
    with path.open("rb") as src:
        if hashlib.file_digest(src, "sha256").hexdigest() != sha:
            raise ValueError(f"Unexpected weights: {path}")


def prepare():
    OUT.mkdir(exist_ok=True, parents=True)
    check(FACE, "aa621017604e941bafbbaf76222eea5a2ffb6e97f9ab7a5daf6c3ef22e7ea60a")
    manifest = json.loads((ROOT / "models/manifest.json").read_bytes())["files"]
    multimodal(manifest)
    for name in ["yunet.onnx", "sface.int8.onnx"]:
        path = ROOT / "models" / name
        check(path, next(m["sha256"] for m in manifest if m["name"] == name))
        model = onnx.load(path)
        graph = model.graph
        if name == "yunet.onnx":
            # Fixed 320-square canvas including letterbox, same fully convolutional heads.
            for i in (2, 3):
                graph.input[0].type.tensor_type.shape.dim[i].dim_value = 320
            for v in graph.output:
                stride = int(v.name.split("_")[-1])
                v.type.tensor_type.shape.dim[1].dim_value = (320 // stride) ** 2
            del graph.value_info[:]
        else:
            # The original lists parameters as optional graph inputs.
            params = {x.name for x in graph.initializer}
            for v in list(graph.input):
                if v.name in params:
                    graph.input.remove(v)
            assert [v.name for v in graph.input] == ["data"]
        onnx.checker.check_model(model, full_check=True)
        onnx.save(model, OUT / name)

    path = ROOT / "engine/src/emotionscope/vision/conv16.safetensors"
    check(path, "2f362d3ff756d13478f661fbe5d51956991803f0264c9cfd1449ea191cad1596")
    weights = load_file(str(path))
    keys = ["center", "scale"] + [
        f"{layer}.{kind}"
        for layer in ("core.0", "core.2", "core.3", "head")
        for kind in ("weight", "bias")
    ]
    with (OUT / "conv16.bin").open("wb") as f:
        for key in keys:
            f.write(np.asarray(weights[key], dtype="<f4").tobytes())


if __name__ == "__main__":
    prepare()
