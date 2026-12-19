from __future__ import annotations

import ctypes
import importlib.util
import os
import re
from pathlib import Path

import numpy as np

_DLL = None


def preload_runtime():
    """Windows also ships an older DLL named onnxruntime.dll. Resolve ours first."""
    global _DLL
    if os.name == "nt" and _DLL is None:
        path = Path(importlib.util.find_spec("onnxruntime").origin).parent / "capi/onnxruntime.dll"
        _DLL = ctypes.WinDLL(str(path))
        # sherpa calls the ORT C API directly; a stale system DLL can cause a native crash.
        get_api = _DLL.OrtGetApiBase
        get_api.restype = ctypes.POINTER(ctypes.c_void_p)
        base = get_api()
        version = ctypes.CFUNCTYPE(ctypes.c_char_p)(base[1])().decode()
        if tuple(map(int, version.split(".")[:2])) < (1, 28):
            raise RuntimeError("ONNX Runtime version mismatch")


def _session(registry, name, device):
    preload_runtime()
    import onnxruntime as ort

    opts = ort.SessionOptions()
    opts.inter_op_num_threads = 1
    opts.intra_op_num_threads = 1
    opts.log_severity_level = 3
    ort.disable_telemetry_events()
    providers = ["CPUExecutionProvider"]
    if device == "cuda":
        # Avoid a separate, exponentially growing memory arena per small network.
        providers.insert(0, ("CUDAExecutionProvider", {"arena_extend_strategy": "kSameAsRequested"}))
    session = ort.InferenceSession(registry.get(name).read_bytes(), opts, providers=providers)
    if device == "cuda" and "CUDAExecutionProvider" not in session.get_providers():
        raise RuntimeError("CUDA provider unavailable")
    return session


def load_cpu_session(registry, name):
    return _session(registry, name, "cpu")


def cuda_reason(min_mb=256):
    try:
        preload_runtime()
        import torch

        if not torch.cuda.is_available():
            return "cuda_unavailable"
        if torch.cuda.mem_get_info()[0] < min_mb * 2**20:
            return "cuda_memory_low"
        import onnxruntime as ort

        if "CUDAExecutionProvider" not in ort.get_available_providers():
            return "cuda_unavailable"
    except (RuntimeError, ImportError, AttributeError, OSError):
        return "cuda_init_failed"
    return None


class OnnxModel:
    """Individual provider selection, with a single CPU replay on a failed CUDA call."""

    def __init__(self, registry, name, version, gpu):
        self.registry, self.name = registry, name
        self.gpu = gpu
        self.info = {"version": version, "backend": "cpu"}
        if gpu:
            reason = cuda_reason()
            if not reason:
                try:
                    self.model = _session(registry, name, "cuda")
                    self.info.update(backend="cuda")
                    return
                except Exception:
                    reason = "cuda_init_failed"
            self.info.update(reason=reason)
        self.model = load_cpu_session(registry, name)

    def run(self, outputs, inputs):
        try:
            return self.model.run(outputs, inputs)
        except Exception:
            if self.info["backend"] != "cuda":
                raise
        self.model = load_cpu_session(self.registry, self.name)
        self.info.update(backend="cpu", reason="cuda_failed")
        return self.model.run(outputs, inputs)


def load_vad(registry, gpu=False):
    return OnnxModel(registry, "silero_vad.onnx", "16k/512", gpu)


class VAD:
    def __init__(self, session):
        self.model = session
        self.state = np.zeros((2, 1, 128), np.float32)
        self.data = np.zeros((1, 576), np.float32)
        self.rate = np.array(16000, np.int64)

    def __call__(self, block):
        self.data[0, 64:] = block
        p, self.state = self.model.run(None, {"input": self.data, "state": self.state, "sr": self.rate})
        self.data[0, :64] = block[-64:]
        return float(p[0, 0])


def cuda_speech_reason(registry):
    """Check provider availability before asking the native decoder for a CUDA session."""
    if reason := cuda_reason(2560):
        return reason
    try:
        import onnxruntime as ort

        ort.disable_telemetry_events()
        if "CUDAExecutionProvider" not in ort.get_available_providers():
            return "cuda_unavailable"
        # This small probe catches missing CUDA/cuDNN DLLs and silent EP fallback.
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 1
        opts.log_severity_level = 3
        check = ort.InferenceSession(
            registry.get("silero_vad.onnx").read_bytes(),
            sess_options=opts,
            providers=["CUDAExecutionProvider"],
        )
        if "CUDAExecutionProvider" not in check.get_providers():
            return "cuda_init_failed"
    except Exception:
        return "cuda_init_failed"
    return None


class Recognizer:
    def __init__(self, registry, device="cpu"):
        preload_runtime()
        import sherpa_onnx

        self.device = device
        weights = "sensevoice.fp32.onnx" if device == "cuda" else "sensevoice.int8.onnx"
        self.model = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=str(registry.get(weights)),
            tokens=str(registry.get("tokens.txt")),
            language="auto",
            use_itn=True,
            num_threads=4,
            provider=device,
        )

    def __call__(self, audio):
        return self.many([audio])[0]

    def many(self, clips):
        streams = []
        for audio in clips:
            stream = self.model.create_stream()
            stream.accept_waveform(16000, audio)
            streams.append(stream)
        if len(streams) == 1:
            self.model.decode_stream(streams[0])
        else:
            self.model.decode_streams(streams)
        return [self.result(stream.result) for stream in streams]

    @staticmethod
    def result(result):
        def strip(s):
            return (s or "").strip("<|> ")

        label = strip(result.emotion)
        raw = label.lower()
        if raw in {"", "emo_unk", "emo_unknown", "unknown", "unk"}:
            raw = "unknown"
        elif raw == "anger":
            raw = "angry"
        events = re.findall(r"<\|([^|>]+)\|>", result.event or "") or (
            [strip(result.event)] if result.event else []
        )
        return dict(
            text=result.text.strip(),
            language=strip(result.lang) or "und",
            raw_label=label,
            label=raw,
            events=events,
            tokens=list(result.tokens),
            timestamps=list(result.timestamps),
        )


def rms(block):
    power = float(np.dot(block, block)) / max(1, len(block))
    return round(10 * np.log10(power), 2) if power > 1e-12 else None


def pitch(block):
    return voiced_features(block)[0]


def voiced_features(block):
    """F0 and the 2–4 kHz / 0.1–2 kHz power ratio on one 16 kHz speech window."""
    if len(block) < 480:
        return None, None
    x = block.astype(np.float64)
    x -= x.mean()
    if np.dot(x, x) / len(x) < 1e-7:
        return None, None
    n = len(x)
    size = 1 << (2 * n - 1).bit_length()
    spec = np.fft.rfft(x, size)
    power = (spec * spec.conj()).real
    corr = np.fft.irfft(power, size)[:n]
    energy = np.concatenate(([0.0], np.cumsum(x * x)))
    lags = np.arange(30, min(n // 2, 274))
    coeff = corr[lags] / np.sqrt(np.maximum(1e-12, energy[n - lags] * (energy[n] - energy[lags])))
    peaks = np.flatnonzero((coeff[1:-1] > coeff[:-2]) & (coeff[1:-1] >= coeff[2:])) + 1
    if len(peaks) == 0:
        return None, None
    cutoff = max(0.48, float(coeff[peaks].max()) * 0.89)
    good = peaks[coeff[peaks] >= cutoff]
    if not len(good):
        return None, None
    j = int(good[0])
    a, b, c = coeff[j - 1 : j + 2]
    offset = 0.5 * (a - c) / (a - 2 * b + c) if a - 2 * b + c else 0
    f0 = round(float(16000 / (lags[j] + offset)), 1)
    # Reuse the autocorrelation FFT. Half-open bands keep the 2 kHz bin unique.
    low = power[(size + 159) // 160 : size // 8].sum()
    high = power[size // 8 : size // 4].sum()
    ratio = round(float(10 * np.log10(high / low)), 2) if low > 0 and high > 0 else None
    return f0, ratio
