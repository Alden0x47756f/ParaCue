"""Exercise real NVDEC after CUDA init and simulate losing it mid-stream."""

from collections import defaultdict
import hashlib
import json
from unittest.mock import patch

from emotionscope.settings import ROOT, runtime_env

runtime_env()
from emotionscope.local_only import install

install()
from emotionscope.sources import file
from emotionscope.sources.ahead import DecodeAhead
import torch


def run(source, start, end):
    meta = file.inspect_file(source)
    assert meta["channels"] == ["visual", "audio"]
    reference = None
    result = {}
    real = file._decode
    for case in ["software", "hardware", "failover"]:
        devices = {}
        pos = defaultdict(list)
        audio = hashlib.sha256()
        frames = 0

        def injected(*args, hw=None):
            nonlocal frames
            for sample in real(*args, hw=hw):
                if case == "failover" and hw and frames == 37:
                    raise RuntimeError("simulated decoder failure")
                if sample.kind == "visual" and hw:
                    frames += 1
                yield sample

        with (
            patch.object(file, "_decode", injected),
            DecodeAhead(
                file.decode(
                    source,
                    meta,
                    meta["channels"],
                    start=start,
                    end=end,
                    max_edge=1440,
                    accelerate=case != "software",
                    decoder=devices,
                )
            ) as items,
        ):
            for sample in items:
                pos[sample.kind].append((sample.us, sample.until))
                if sample.kind == "audio":
                    audio.update(sample.value.tobytes())
                else:
                    assert sample.value.shape == (810, 1440, 3)
        pts = pos, audio.hexdigest()
        if reference is None:
            reference = pts
        assert reference == pts, (
            case,
            devices,
            {kind: len(seq) for kind, seq in pos.items()},
        )
        assert len(pos["visual"]) > 37 and len(pos["audio"]) > 37
        if case == "hardware":
            assert devices["backend"] == "cuda" and frames == len(pos["visual"]), (
                devices
            )
        elif case == "failover":
            assert devices.get("reason") == "nvdec_failed" and frames == 37, devices
        else:
            assert devices["backend"] == "cpu"
        result[case] = dict(
            frames=len(pos["visual"]),
            audio_blocks=len(pos["audio"]),
            device=devices,
            hardware_frames=frames,
        )
        print(
            meta["video"]["width"], case, devices, len(pos["visual"]), len(pos["audio"])
        )
    return result


if __name__ == "__main__":
    marker = torch.ones(24, device="cuda")
    fixtures = ROOT / ".dev/gpu-study"
    report = {
        "device": torch.cuda.get_device_name(),
        "checks": "Exact PTS per stream, mono PCM SHA-256 and decoded RGB shape. Decoder failure injected after 37 frames.",
        "1080p": run(fixtures / "长片 1080p.mp4", 8733, 14500),
        "2160p": run(fixtures / "短片 2160p.mp4", 0, None),
    }
    assert marker.sum().item() == 24
    (ROOT / "benchmarks/nvdec-recovery.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf8"
    )
