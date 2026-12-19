"""Assemble a personal Windows build from the locked environment, without data or dev tools."""

from __future__ import annotations

import argparse
import hashlib
from importlib import metadata
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
from zipfile import ZipFile, ZIP_DEFLATED
import tomllib

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "engine"
DEV = ROOT / ".dev"
VERSION = tomllib.loads((ENGINE / "pyproject.toml").read_text(encoding="utf8"))[
    "project"
]["version"]


def cp(src, dst):
    if not src.is_file():
        raise FileNotFoundError(src)
    dst.parent.mkdir(parents=True, exist_ok=True)
    if (
        not dst.exists()
        or dst.stat().st_size != src.stat().st_size
        or dst.stat().st_mtime_ns != src.stat().st_mtime_ns
    ):
        shutil.copy2(src, dst)


def tree(src, dst, exclude=()):
    if not src.is_dir():
        raise FileNotFoundError(src)
    for root, dirs, files in os.walk(src):
        dirs[:] = [
            n
            for n in dirs
            if n
            not in (*exclude, "__pycache__", ".git", ".ruff_cache", ".pytest_cache")
        ]
        for name in files:
            if name.endswith((".pyc", ".pyo")) or name in exclude:
                continue
            path = Path(root) / name
            cp(path, dst / path.relative_to(src))


def single(pattern):
    found = sorted(DEV.glob(pattern))
    if not found:
        raise FileNotFoundError(pattern)
    return found[-1]


def sha256(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def build_python(out, licenses, crt):
    if sys.version_info[:2] != (3, 12) or sys.prefix == sys.base_prefix:
        raise SystemExit("Use engine/.venv/Scripts/python.exe")
    src = Path(sys.base_prefix)
    for name in (
        "python.exe",
        "pythonw.exe",
        "python3.dll",
        "python312.dll",
        "LICENSE.txt",
    ):
        cp(src / name, out / name)
    cp(src / "LICENSE.txt", licenses / "Python.txt")
    tree(crt, out)
    tree(src / "DLLs", out, ("_tkinter.pyd", "tcl86t.dll", "tk86t.dll"))
    tree(
        src / "Lib",
        out / "Lib",
        (
            "site-packages",
            "test",
            "tests",
            "idlelib",
            "tkinter",
            "turtledemo",
            "ensurepip",
            "venv",
        ),
    )
    # An isolated ._pth file keeps registry entries and the user's Python paths out of the process.
    (out / "python312._pth").write_text(
        ".\nLib\nDLLs\nLib/site-packages\nimport site\n", encoding="ascii"
    )
    site = Path(sys.prefix) / "Lib/site-packages"
    deps = subprocess.check_output(
        [
            "uv",
            "export",
            "--project",
            str(ENGINE),
            "--no-dev",
            "--no-emit-project",
            "--no-hashes",
            "--frozen",
        ],
        text=True,
        encoding="utf-8",
        cwd=ROOT,
    )
    pinned = dict(re.findall(r"(?m)^([A-Za-z0-9_.-]+)==([^ ;\r\n]+)", deps))
    assert "torch" in pinned and "mediapipe" in pinned
    inventory = []
    for name, ver in sorted(pinned.items()):
        dist = metadata.distribution(name)
        if dist.version != ver:
            raise ValueError((name, ver, dist.version))
        meta = dist.metadata
        terms = (meta.get("License-Expression") or meta.get("License") or "").split(
            "\n"
        )[0][:160]
        notices = []
        for item in dist.files or ():
            rel = Path(str(item))
            if rel.is_absolute() or ".." in rel.parts or "__pycache__" in rel.parts:
                continue
            if any(
                n.lower() in ("tests", "test", "benchmarks", "demos", "__tests__")
                for n in rel.parts[:-1]
            ):
                continue
            if rel.as_posix().startswith(
                (
                    "torch/include/",
                    "torch/share/",
                    "torch/bin/",
                    "Pythonwin/",
                    "win32comext/",
                )
            ):
                continue
            if rel.suffix.lower() in (
                ".pyc",
                ".pyo",
                ".lib",
                ".pdb",
                ".chm",
                ".exp",
            ) or rel.name.lower() in {"direct_url.json", "uv_cache.json", "installer"}:
                continue
            path = site / rel
            if not path.is_file():
                continue
            if any(
                token in rel.name.lower()
                for token in (
                    "licence",
                    "license",
                    "copying",
                    "notice",
                    "third_party_software",
                )
            ):
                notices.append(str(rel.as_posix()))
            cp(path, out / "Lib/site-packages" / rel)
        inventory.append(
            {"name": name, "version": ver, "license": terms, "notices": notices}
        )
    (licenses / "python-packages.json").write_text(
        json.dumps(inventory, indent=2, ensure_ascii=False), encoding="utf8"
    )
    cp(ENGINE / "vendor/feat/LICENSE", licenses / "Py-Feat.txt")
    print(
        "Python", sys.version.split()[0], "runtime packages", len(inventory), flush=True
    )


def applications(licenses):
    # Keep original license files for direct UI dependencies and the native dependency inventory.
    package = json.loads((ROOT / "desktop/package.json").read_bytes())
    ui = []
    for name in package["dependencies"]:
        folder = ROOT / "desktop/node_modules" / name
        spec = json.loads((folder / "package.json").read_bytes())
        ui.append(dict(name=name, version=spec["version"], license=spec.get("license")))
        for file in folder.glob("LICENSE*"):
            if file.is_file():
                cp(file, licenses / "ui" / (name.replace("/", "-") + "-" + file.name))
    (licenses / "ui.json").write_text(json.dumps(ui, indent=2), encoding="utf8")
    host = ROOT / "desktop/src-tauri"
    tree_cmd = [
        "cargo",
        "tree",
        "--locked",
        "--offline",
        "--edges",
        "normal",
        "--prefix",
        "none",
        "--no-dedupe",
        "--format",
        "{p}|{l}|{r}",
        "--target",
        "x86_64-pc-windows-msvc",
    ]
    lines = subprocess.check_output(
        tree_cmd, text=True, encoding="utf8", cwd=host
    ).splitlines()
    rows = sorted(set(r for r in lines if not r.startswith("emotionscope-host")))
    (licenses / "rust-dependencies.txt").write_text(
        "Name and version | SPDX license | Repository\n" + "\n".join(rows) + "\n",
        encoding="utf8",
    )


def runtime(dst):
    licenses = dst / "licenses"
    licenses.mkdir(exist_ok=True, parents=True)
    crt = (
        Path(os.environ["ES_CRT"])
        if "ES_CRT" in os.environ
        else single("vc/VC/Redist/MSVC/*/x64/Microsoft.VC143.CRT")
    )
    wv = (
        Path(os.environ["ES_WEBVIEW2"])
        if "ES_WEBVIEW2" in os.environ
        else single("wv/Microsoft.WebView2.FixedVersionRuntime.*.x64")
    )
    ff = Path(os.environ.get("ES_FFMPEG") or shutil.which("ffmpeg.exe")).resolve()
    run = dst / "runtime"
    build_python(run / "python", licenses, crt)
    print("Fixed runtime", wv.name, flush=True)
    assert (wv / "msedgewebview2.exe").is_file()
    tree(wv, run / "webview2")
    for p in (ff, ff.with_name("ffprobe.exe")):
        cp(p, run / "ffmpeg" / p.name)
    cp(ff.parent.parent / "LICENSE", licenses / "FFmpeg.txt")
    cp(ff.parent.parent / "README.txt", licenses / "FFmpeg-readme.txt")
    version = subprocess.check_output([str(ff), "-version"], text=True, encoding="utf8")
    (licenses / "FFmpeg-version.txt").write_text(version, encoding="utf8")
    (licenses / "runtime.json").write_text(
        json.dumps(
            {
                "cpython": sys.version.split()[0],
                "uv_lock_sha256": sha256(ENGINE / "uv.lock"),
                "webview2": wv.name,
                "visual_cpp": crt.parent.parent.name,
            },
            indent=2,
        ),
        encoding="utf8",
    )


def stage(dst, qa):
    licenses = dst / "licenses"
    manifest = ROOT / "models/manifest.json"
    cp(manifest, dst / "models/manifest.json")
    for row in json.loads(manifest.read_bytes())["files"]:
        # Only ship converted OpenCV graphs. Other weights are fetched by the user.
        if not qa and "build" not in row:
            continue
        path = ROOT / "models" / row["name"]
        if sha256(path) != row["sha256"]:
            raise ValueError("Weight checksum mismatch: " + row["name"])
        cp(path, dst / "models" / path.name)
    for file in (ROOT / "models").glob("*.LICENSE"):
        cp(file, dst / "models" / file.name)
    cp(ENGINE / "run.py", dst / "engine/run.py")
    for sub in ("src/emotionscope", "vendor/feat"):
        tree(ENGINE / sub, dst / "engine" / sub)
    target = ROOT / "desktop/src-tauri/target/release"
    binary = DEV / "ParaCue-QA.exe" if qa else target / "ParaCue.exe"
    if not qa and b"EMOTIONSCOPE_QA_PORT" in binary.read_bytes():
        raise ValueError("Run the normal release build without qa-ui first")
    cp(binary, dst / "ParaCue.exe")
    cp(target / "paracue-cli.exe", dst / "paracue-cli.exe")
    defaults = ROOT / "config/defaults.json"
    options = json.loads(defaults.read_bytes())
    if (
        options["network"] != "local_only"
        or options["api"]["enabled"]
        or options["save_transcript"]
    ):
        raise ValueError(
            "Refuse to package an online or transcript-enabled configuration"
        )
    cp(defaults, dst / "config/settings.json")
    (dst / "data").mkdir(exist_ok=True)
    applications(licenses)
    for f in [
        "LICENSE",
        "tools/weights.py",
        "Setup-Models.cmd",
        "docs/openapi.json",
        "docs/event.schema.json",
        "docs/modules.md",
        "docs/使用说明.md",
    ]:
        cp(ROOT / f, dst / f)
    print("Staged", dst.name, "(QA)" if qa else "(normal)", flush=True)


def verify_windows_icon(binary: bytes):
    """Check each ICO image, including the small taskbar sizes, in the PE resources."""
    icon = (ROOT / "desktop/src-tauri/icons/icon.ico").read_bytes()
    reserved, kind, count = struct.unpack_from("<HHH", icon)
    if reserved or kind != 1 or not count:
        raise ValueError("Invalid Windows ICO")
    for i in range(count):
        size, offset = struct.unpack_from("<II", icon, 6 + 16 * i + 8)
        if not size or offset + size > len(icon) or icon[offset : offset + size] not in binary:
            raise ValueError("Rebuild the desktop application with the current Windows icon")


def archive(dst):
    if dst.name != "ParaCue" or any((dst / "data").iterdir()):
        raise ValueError("Use a clean staging directory with empty data")
    binary = (dst / "ParaCue.exe").read_bytes()
    if b"EMOTIONSCOPE_QA_PORT" in binary:
        raise ValueError("QA build cannot be distributed")
    verify_windows_icon(binary)
    if os.fsencode(Path.home()) in binary:
        raise ValueError("Rebuild with tools/build-local.ps1 to remove private paths")
    allowed = {"manifest.json", "sface.cuda.onnx", "yunet.cuda.safetensors"}
    if any(p.name not in allowed and p.suffix != ".LICENSE" for p in (dst / "models").iterdir()):
        raise ValueError("Unexpected weights in public package")
    if not (dst / "Setup-Models.cmd").is_file() or not (dst / "tools/weights.py").is_file():
        raise ValueError("Missing model setup")
    zipfile = dst.parent / f"ParaCue-{VERSION}-win-x64.zip"
    if (
        not (dst / "runtime/python/python312.dll").is_file()
        or not (dst / "runtime/webview2/msedgewebview2.exe").is_file()
    ):
        raise ValueError("Incomplete portable runtime")
    if (
        not (dst / "ParaCue.exe").is_file()
        or not (dst / "runtime/ffmpeg/ffmpeg.exe").is_file()
    ):
        raise ValueError("Incomplete application")
    if not (dst / "docs/使用说明.md").is_file():
        raise ValueError("Missing user guide")
    if (dst / "config/settings.json").read_bytes() != (
        ROOT / "config/defaults.json"
    ).read_bytes():
        raise ValueError("Unexpected settings in package")
    paths = sorted(f for f in dst.rglob("*") if f.is_file())
    if any(
        "__pycache__" in p.parts
        or p.name in {"control.json", "engine.json", ".env", "direct_url.json"}
        for p in paths
    ):
        raise ValueError("Unexpected local files in package")
    manifest = dst / "licenses/SHA256SUMS"
    manifest.write_text(
        "".join(
            sha256(p) + "  " + p.relative_to(dst).as_posix() + "\n"
            for p in paths
            if p != manifest
        ),
        encoding="utf8",
    )
    print("Compressing", len(paths), "files", flush=True)
    if archiver := os.environ.get("ES_7ZIP_VOLUMES"):
        base = zipfile.with_suffix(".7z")
        if any(base.parent.glob(base.name + "*")):
            raise FileExistsError(base)
        subprocess.run(
            [archiver, "a", "-t7z", "-mx=3", "-ms=128m", "-mmt=8", "-v1900m",
             "-bsp0", str(base), dst.name],
            cwd=dst.parent,
            check=True,
        )
        parts = sorted(base.parent.glob(base.name + ".[0-9][0-9][0-9]"))
        subprocess.run([archiver, "t", str(parts[0])], check=True)
        base.with_suffix(".sha256").write_text(
            "".join(sha256(p) + "  " + p.name + "\n" for p in parts), encoding="ascii"
        )
        return
    tmp = zipfile.with_suffix(".zip.partial")
    if archiver := os.environ.get("ES_7ZIP"):
        if tmp.exists():
            raise FileExistsError(tmp)
        subprocess.run(
            [archiver, "a", "-tzip", "-mm=Deflate", "-mx=3", "-mmt=8", "-bsp0", str(tmp), dst.name],
            cwd=dst.parent,
            check=True,
        )
        with ZipFile(tmp) as packaged:
            expected = {p.relative_to(dst.parent).as_posix() for p in paths + [manifest]}
            if {e.filename for e in packaged.infolist() if not e.is_dir()} != expected:
                raise ValueError("Archive contents changed while packing")
            packaged.getinfo("ParaCue/data/")
    else:
        with ZipFile(tmp, "w", ZIP_DEFLATED, compresslevel=5, allowZip64=True) as output:
            output.mkdir("ParaCue/data/")
            for p in [p for p in paths if p != manifest] + [manifest]:
                output.write(p, p.relative_to(dst.parent).as_posix())
    tmp.replace(zipfile)
    digest = sha256(zipfile)
    zipfile.with_suffix(".zip.sha256").write_text(
        digest + "  " + zipfile.name + "\n", encoding="ascii"
    )
    print(zipfile, digest, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--qa", action="store_true")
    parser.add_argument(
        "--only", choices=("runtime", "stage", "archive", "all"), default="all"
    )
    args = parser.parse_args()
    dst = (DEV / "portable" if args.qa else ROOT / "dist" / VERSION) / "ParaCue"
    if not args.qa and (dst / "data").is_dir() and any((dst / "data").iterdir()):
        raise SystemExit(
            "Choose a clean output folder. Existing user data will not be overwritten."
        )
    if args.only in ("all", "runtime"):
        runtime(dst)
    if args.only in ("all", "stage"):
        stage(dst, args.qa)
    if not args.qa and args.only in ("all", "archive"):
        archive(dst)
