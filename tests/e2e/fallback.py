"""Validate CUDA preference and CPU fallbacks without touching driver or global configuration."""

from __future__ import annotations

import json
import os
from unittest.mock import patch

# Applied only to this test process, before importing torch. Actual CPU inference is used.
os.environ["CUDA_VISIBLE_DEVICES"] = "-1"
from emotionscope.settings import ROOT, ModelRegistry, runtime_env

runtime_env()
from emotionscope.local_only import install

install()
from emotionscope.vision.models import ExpressionModel, YuNet
import torch
import cv2
import numpy as np


def main():
    registry = ModelRegistry("models")
    raw = np.fromfile(
        ROOT / ".dev/feat/feat/tests/data/single_face.jpg", dtype=np.uint8
    )
    arr = cv2.cvtColor(cv2.imdecode(raw, cv2.IMREAD_COLOR), cv2.COLOR_BGR2RGB)
    face = YuNet(registry).detect(arr)[0]
    report = {}

    def measure(model, reason):
        assert model.device == "cpu" and model.reason == reason
        assert model.cpu_threads == torch.get_num_threads() == 4
        result = model.infer(arr, face)[0]
        assert abs(sum(result["scores"].values()) - 1) < 0.001
        report[reason or "force_cpu"] = {**model.runtime(), "top": result["top"]}
        return np.array(list(result["scores"].values()))

    assert not torch.cuda.is_available()
    reference = measure(ExpressionModel(registry, "cpu"), None)
    cases = []
    cases.append(measure(ExpressionModel(registry, "auto"), "cuda_unavailable"))
    with patch.object(torch.cuda, "is_available", return_value=True):
        with patch.object(
            torch.cuda, "mem_get_info", return_value=(64 * 2**20, 16384 * 2**20)
        ):
            cases.append(measure(ExpressionModel(registry, "auto"), "cuda_memory_low"))
        with patch.object(
            torch.cuda,
            "mem_get_info",
            side_effect=RuntimeError("simulated initialization failure"),
        ):
            cases.append(measure(ExpressionModel(registry, "auto"), "cuda_init_failed"))
        with patch.object(
            torch.cuda, "mem_get_info", return_value=(4 * 2**30, 16 * 2**30)
        ):
            load = ExpressionModel.load

            def limited(self):
                if self.device == "cuda":
                    raise torch.cuda.OutOfMemoryError("simulated")
                load(self)

            with patch.object(ExpressionModel, "load", limited):
                cases.append(measure(ExpressionModel(registry, "auto"), "cuda_oom"))
    model = ExpressionModel(registry, "cpu")
    model.device = "cuda"

    class LostDevice:
        def __call__(self, *args):
            raise RuntimeError("simulated device lost")

    model.model = LostDevice()
    assert model.infer(arr, face)[0]["scores"]
    cases.append(measure(model, "cuda_failed"))
    delta = max(float(np.max(np.abs(reference - row))) for row in cases)
    assert delta < 1e-5
    report["max_cpu_score_delta"] = delta
    report["method"] = (
        "CUDA_VISIBLE_DEVICES=-1 for this process. Memory and device errors injected. Real CPU model inference."
    )
    (ROOT / "benchmarks/cpu-fallback.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf8"
    )
    print("passed", list(report), delta)


if __name__ == "__main__":
    main()
