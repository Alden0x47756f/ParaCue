"""A failed CUDA call is simulated. Models, demux, flow, CPU fallback and storage are real."""

from __future__ import annotations
import json
from pathlib import Path
import tempfile
from unittest.mock import patch
import numpy as np
from emotionscope.settings import ROOT, Settings, runtime_env

runtime_env()
from emotionscope.local_only import install

install()
from emotionscope.audio.models import preload_runtime

preload_runtime()
from emotionscope.service import SessionService
from emotionscope.contracts import Query, SessionRequest, Payloads
from emotionscope.vision.models import ExpressionModel
from emotionscope.vision.cuda_yunet import CudaYuNet
from models import wait_for
import torch


def run():
    report = {
        "fixture": "single_face.mp4 loop with sherpa zh.wav",
        "gpu": torch.cuda.get_device_name(),
        "cases": {},
    }
    source = ROOT / ".dev/samples/中文 访谈样片.mp4"
    with tempfile.TemporaryDirectory(dir=ROOT / ".dev") as td:
        svc = SessionService(Path(td), settings=Settings(gpu_batch=64))
        try:
            asset = svc.import_file(source)
            req = SessionRequest(
                mode="batch",
                source={"kind": "asset", "asset_id": asset["asset_id"]},
                channels=asset["channels"],
                modules=list(Payloads),
                retention={"mesh": True, "transcript": True},
            )
            assert req.vision == "pyfeat" and req.backend == "auto"
            reference = None
            for case in (
                "baseline",
                "infer_oom",
                "detector_oom",
                "cpu_after_oom",
                "recovered",
            ):
                failed = []
                state = [0]
                target, method = (
                    (CudaYuNet, "detect_many")
                    if case == "detector_oom"
                    else (ExpressionModel, "infer_many")
                )
                real = getattr(target, method)

                def injected(obj, group):
                    if (
                        obj.device == "cuda"
                        and state[0] >= 64
                        and (
                            (case in {"infer_oom", "detector_oom"} and len(group) > 8)
                            or case == "cpu_after_oom"
                        )
                    ):
                        failed.append(len(group))
                        raise torch.cuda.OutOfMemoryError(
                            "injected at the second batch"
                        )
                    rows = real(obj, group)
                    state[0] += len(group)
                    return rows

                with patch.object(target, method, injected):
                    sid = svc.create(req)["id"]
                    info = wait_for(svc, sid, {"completed"})
                events = list(svc.store.iterate(sid, Query(limit=99)))
                rows = [r for r in events if r["topic"] != "system.quality"]
                keys = [
                    (
                        r["topic"],
                        r["event_id"],
                        r["start_ms"],
                        r["end_ms"],
                        r["status"],
                        r["data"].get("top"),
                        r["data"].get("kind"),
                        r["data"].get("peak_ms"),
                        r["data"].get("text"),
                    )
                    for r in rows
                ]
                scores = np.array(
                    [
                        list(r["data"]["scores"].values())
                        for r in rows
                        if r["topic"] == "face.expression"
                    ]
                )
                if reference is None:
                    reference = (keys, scores)
                if keys != reference[0]:
                    print(
                        case,
                        "difference",
                        next(
                            ((a, b) for a, b in zip(keys, reference[0]) if a != b), None
                        ),
                        flush=True,
                    )
                assert keys == reference[0]
                assert sum(r["topic"] == "face.mesh" for r in rows) == 165
                assert info["dropped"] == 0 and info["vision_counts"]["frames"] == 165
                assert len(scores) == 55
                delta = float(np.max(np.abs(scores - reference[1])))
                assert delta < 0.005
                model = info["backend"]["pyfeat"]
                detector = info["backend"]["yunet"]
                assert info["request"]["gpu_batch"] == 64 and model["batch_peak"] == 64
                if case == "cpu_after_oom":
                    assert model["backend"] == detector["backend"] == "cpu"
                    assert model["reason"] == "cuda_oom" and model["batch_limit"] == 1
                    assert failed == [64, 32, 16, 8, 4, 2, 1]
                elif case.endswith("_oom"):
                    assert model["backend"] == detector["backend"] == "cuda"
                    assert failed == [64, 32, 16] and model["batch_limit"] == 8
                    assert sum(e["reason"] == "batch_reduced" for e in events) == 1
                else:
                    assert (
                        not failed
                        and model["backend"] == detector["backend"] == "cuda"
                        and model["batch_limit"] == 64
                    )
                print(
                    case,
                    model["backend"],
                    model["batch_limit"],
                    len(keys),
                    delta,
                    flush=True,
                )
                report["cases"][case] = dict(
                    failed_batches=failed,
                    final_limit=model["batch_limit"],
                    backend=model["backend"],
                    frame_count=info["vision_counts"]["frames"],
                    events_without_quality=len(keys),
                    same_event_ids_order_timestamps_top_actions_text=True,
                    max_score_delta=delta,
                )
                (ROOT / "benchmarks/batch-fallback.json").write_text(
                    json.dumps(report, indent=2) + "\n", encoding="utf8"
                )
        finally:
            svc.close()


if __name__ == "__main__":
    run()
