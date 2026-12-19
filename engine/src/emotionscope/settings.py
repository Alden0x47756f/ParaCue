"""Portable paths and read-through model verification. No network operations."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import shutil
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field
from .contracts import Backend, BatchSize, BodyModel, Devices, ServiceError

ROOT = Path(os.getenv("EMOTIONSCOPE_ROOT", Path(__file__).resolve().parents[3])).resolve()
DATA = Path(os.getenv("EMOTIONSCOPE_DATA", ROOT / "data")).resolve()
CONFIG = Path(os.getenv("EMOTIONSCOPE_SETTINGS", ROOT / "config/settings.json")).resolve()


def default_batch():
    """Conservative first run when the portable folder lands on a different GPU.
    Query the NVIDIA driver, without importing Torch or starting a model at app launch.
    """
    if os.name != "nt":
        return 1
    try:
        import ctypes

        driver = ctypes.WinDLL("nvcuda.dll", winmode=0x800)
        device = ctypes.c_int()
        size = ctypes.c_size_t()
        if driver.cuInit(0) or driver.cuDeviceGet(ctypes.byref(device), 0):
            return 1
        if driver.cuDeviceTotalMem_v2(ctypes.byref(size), device):
            return 1
        return 64 if size.value >= 15 * 2**30 else 1
    except (AttributeError, OSError, ValueError):
        return 1


class ApiConfig(BaseModel):
    enabled: bool = False
    port: int = Field(ge=1024, le=65535, default=18765)


class CliConfig(BaseModel):
    permissions: list[str] = ["read"]
    # Only the desktop can grant a local directory for CLI batch imports.
    import_root: str | None = None
    topics: list[str] = [
        "face.expression",
        "face.action",
        "audio.vad",
        "audio.prosody",
        "audio.expression",
        "state.expression",
        "system.quality",
    ]


class Settings(BaseModel):
    version: Literal[1] = 1
    backend: Backend = "auto"
    devices: Devices = Field(default_factory=Devices)
    subject: Literal["single", "multi"] = "single"
    enable_body: bool = False
    body_model: BodyModel = "temporal"
    model_dir: str = "models"
    vision: Literal["hybrid", "mediapipe", "pyfeat"] = "pyfeat"
    gpu_batch: BatchSize = Field(default_factory=default_batch)
    speech_backend: Literal["auto", "cpu", "cuda"] = "auto"
    speed: Literal["light", "standard", "native"] = "standard"
    history: bool = True
    save_transcript: bool = True
    enable_transcript: bool = True
    cache_limit_mb: int = Field(default=4096, ge=64, le=262144)
    cache_ttl_hours: int = Field(default=24, ge=1, le=720)
    network: Literal["local_only", "fetch_only"] = "local_only"
    shortcuts: dict[str, str] = {
        "region": "Ctrl+Alt+A",
        "pause": "Ctrl+Alt+S",
        "marker": "Ctrl+Alt+M",
        "finish": "Ctrl+Alt+E",
    }
    api: ApiConfig = ApiConfig()
    cli: CliConfig = CliConfig()
    benchmark_seen: bool = False

    @classmethod
    def read(cls):
        if CONFIG.is_file():
            try:
                raw = json.loads(CONFIG.read_bytes().removeprefix(b"\xef\xbb\xbf"))
                if (
                    isinstance(raw, dict)
                    and "devices" not in raw
                    and raw.get("backend", "auto") == "auto"
                    and raw.get("speech_backend") == "cpu"
                ):
                    raw["backend"] = "mixed"
                return cls.model_validate(raw)
            except (ValueError, OSError) as e:
                raise ServiceError(
                    "CONFIG_INVALID", "请检查 config/settings.json 的格式或数值。", 409
                ) from e
        return cls()

    def save(self, *, backup_invalid=False):
        CONFIG.parent.mkdir(parents=True, exist_ok=True)
        if backup_invalid and CONFIG.is_file():
            backup = CONFIG.with_name("settings.backup-" + secrets.token_hex(5) + ".json")
            shutil.copyfile(CONFIG, backup)
        tmp = CONFIG.with_suffix(".tmp")
        tmp.write_text(self.model_dump_json(indent=2) + "\n", encoding="utf8")
        tmp.replace(CONFIG)


def local_path(value: str | Path) -> Path:
    raw = os.path.abspath(value)
    if raw.startswith(("\\\\", "//")) or ":" in raw[2:]:
        raise ServiceError("LOCAL_ONLY", "仅支持本机文件。", 403)
    p = Path(raw).resolve()
    if str(p).startswith(("\\\\", "//")):
        raise ServiceError("LOCAL_ONLY", "仅支持本机文件。", 403)
    if os.name == "nt":
        import ctypes

        if ctypes.windll.kernel32.GetDriveTypeW(p.anchor) == 4:
            raise ServiceError("LOCAL_ONLY", "请先将网络共享文件复制到本机。", 403)
    return p


def digest(path: Path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class ModelRegistry:
    def __init__(self, directory="models"):
        self.base = local_path(ROOT / directory)
        self.files = {
            r["name"]: r for r in json.loads((ROOT / "models/manifest.json").read_text("utf8"))["files"]
        }
        self.verified = {}

    def get(self, name):
        record = self.files[name]
        path = local_path(self.base / name)
        if not path.is_file():
            raise ServiceError(
                "MODEL_MISSING", f"模型目录缺少 {name}，请导入离线模型。", 409, details=[record]
            )
        stamp = (path.stat().st_mtime_ns, path.stat().st_size)
        if self.verified.get(name) != stamp:
            if digest(path) != record["sha256"]:
                raise ServiceError(
                    "MODEL_CORRUPT", f"{name} 校验失败，请替换为匹配的版本。", 409, details=[record]
                )
            self.verified[name] = stamp
        return path

    def check(self):
        result = {}
        for name, spec in self.files.items():
            try:
                self.get(name)
                reason = None
            except (ServiceError, OSError) as exc:
                reason = exc.error["code"] if isinstance(exc, ServiceError) else "UNREADABLE"
            result[name] = {**spec, "ready": reason is None, "reason": reason}
        return result


def ffmpeg():
    exe = ROOT / "runtime/ffmpeg/ffmpeg.exe"
    if exe.is_file():
        return str(exe)
    if not (ROOT / "runtime/python").exists():
        import shutil

        dev = shutil.which("ffmpeg")
        if dev:
            return dev
    raise ServiceError("FFMPEG_MISSING", "随包的 FFmpeg 不完整。", 409)


def runtime_env():
    # Set before any model libraries are loaded. These overrides apply only to this process.
    os.environ.update(
        HF_HUB_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
        DO_NOT_TRACK="1",
        TRANSFORMERS_OFFLINE="1",
        OMP_NUM_THREADS="4",
        MKL_NUM_THREADS="4",
        TORCH_HOME=str(DATA / "runtime/torch"),
        HF_HOME=str(DATA / "runtime/hf"),
        MPLCONFIGDIR=str(DATA / "runtime/mpl"),
        MPLBACKEND="Agg",
        OPENCV_VIDEOIO_DEBUG="0",
        OPENCV_OPENCL_RUNTIME="disabled",
        PYTHONUTF8="1",
        GLOG_minloglevel="2",
        TF_CPP_MIN_LOG_LEVEL="2",
    )
