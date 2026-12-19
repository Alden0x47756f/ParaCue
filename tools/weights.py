"""Verify a build's offline model inventory. Network access is opt-in."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import tarfile
import tempfile
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
SPEECH = {
    "sensevoice.int8.onnx": "model.int8.onnx",
    "sensevoice.fp32.onnx": "model.onnx",
    "tokens.txt": "tokens.txt",
}


def digest(source):
    with source.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def fetch(url, out):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in {
        "huggingface.co",
        "github.com",
        "storage.googleapis.com",
        "raw.githubusercontent.com",
        "media.githubusercontent.com",
    }:
        raise ValueError("Unexpected download origin")
    print("Downloading", out.name, flush=True)
    with urlopen(url, timeout=90) as response, out.open("xb") as stream:
        while block := response.read(1024 * 1024):
            if stream.tell() + len(block) > 2**31:
                raise ValueError("Model archive too large")
            stream.write(block)
            if stream.tell() % (64 * 1024**2) == 0:
                print(f"  {stream.tell() // 1024**2} MiB", flush=True)


def install_verified(row, source, dest):
    if digest(source) != row["sha256"]:
        raise ValueError("Digest mismatch for " + row["name"])
    # Use a same-volume temporary path. Never replace the user's existing file.
    if not dest.exists():
        source.rename(dest)


def extract_weights(archive, wanted, stage, dest):
    remaining = {r.get("archive_member") or SPEECH[r["name"]]: r for r in wanted}
    with tarfile.open(archive, "r|bz2") as src:
        for entry in src:
            name = PurePosixPath(entry.name).name
            if name not in remaining or not entry.isfile():
                continue
            if not 0 < entry.size < 2**31:
                raise ValueError("Unexpected archive member length")
            row = remaining.pop(name)
            tmp = stage / row["name"]
            with src.extractfile(entry) as source, tmp.open("xb") as output:
                shutil.copyfileobj(source, output, 1024 * 1024)
            install_verified(row, tmp, dest / tmp.name)
            if not remaining:
                return
    raise ValueError("Missing model files: " + str(list(remaining)))


def check(folder, download=False, archive=None):
    files = json.loads((ROOT / "models/manifest.json").read_bytes())["files"]
    if download or archive:
        folder.mkdir(exist_ok=True, parents=True)
    absent = []
    for row in files:
        name = row["name"]
        if Path(name).name != name or ":" in name:
            raise ValueError("Invalid model file name")
        source = folder / name
        if not source.is_file():
            absent.append(row)
        elif digest(source) != row["sha256"]:
            raise ValueError("Existing file has a different digest and was left untouched: " + name)
        else:
            print("OK", name)
    if not absent:
        return
    if not download and not archive:
        raise SystemExit("Missing: " + ", ".join(r["name"] for r in absent))
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        stage = Path(tmp)
        grouped = [r for r in absent if r["name"] in SPEECH]
        if grouped:
            if not archive:
                archive = stage / "speech.tar.bz2"
                fetch(grouped[0]["url"], archive)
            extract_weights(archive, grouped, stage, folder)
        if download:
            for row in absent:
                if row["name"] in SPEECH or "build" in row:
                    continue
                if row.get("archive_member"):
                    temp = stage / (row["name"] + ".tar.bz2")
                    fetch(row["url"], temp)
                    extract_weights(temp, [row], stage, folder)
                    continue
                temp = stage / row["name"]
                fetch(row["url"], temp)
                install_verified(row, temp, folder / temp.name)
            for row in absent:
                if row.get("build") == "tools/convert_yunet.py":
                    from convert_yunet import convert
                elif row.get("build") == "tools/convert_sface.py":
                    from convert_sface import convert
                else:
                    continue
                dest = stage / row["name"]
                dest.write_bytes(convert(folder / row["source"]))
                install_verified(row, dest, folder / dest.name)
    check(folder)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=ROOT / "models")
    parser.add_argument(
        "--fetch-missing",
        action="store_true",
        help="Use manifest URLs after reviewing model licenses",
    )
    parser.add_argument("--speech-archive", type=Path, help="Optional local sherpa-onnx .tar.bz2")
    args = parser.parse_args()
    check(args.folder.resolve(), args.fetch_missing, args.speech_archive)
