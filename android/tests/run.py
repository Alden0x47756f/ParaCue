"""Check the Android Java pipeline on Windows using two local videos with different subjects."""

import hashlib
import os
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

import cv2
import numpy as np
from emotionscope.vision import temporal

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SRC = HERE.parent / "src/org/paracue/beta"
JDK = Path(os.environ["JAVA_HOME"]) / "bin"
JAR = ROOT / ".dev/pyfeat-apk/win.jar"
SHA = "5933bbc0c6c4d89afc04bf7c11011de23a947509c1352e5bf5936e62a84e4d10"


def fixtures(directory, videos):
    x = np.random.default_rng(5).uniform(0, 1, (24, 29)).astype("f")
    ref = np.concatenate([x.ravel(), temporal.predict(x, temporal.weights())])
    ref.astype("<f").tofile(directory / "ref.bin")
    for i, video in enumerate(videos):
        v = cv2.VideoCapture(video)
        try:
            v.set(cv2.CAP_PROP_POS_MSEC, 5000)
            ok, img = v.read()
            if not ok:
                raise ValueError(f"Cannot read frame from {video}")
            img = cv2.resize(img, (640, 360))
            cv2.cvtColor(img, cv2.COLOR_BGR2BGRA).tofile(directory / f"{i}.bin")
        finally:
            v.release()


def check(directory):
    if not JAR.exists():
        JAR.parent.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(
            "https://repo.maven.apache.org/maven2/com/microsoft/onnxruntime/onnxruntime/1.29.0/onnxruntime-1.29.0.jar",
            JAR,
        )
    with JAR.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != SHA:
            raise ValueError("Unexpected ONNX Runtime jar")
    subprocess.run(
        [
            JDK / "javac.exe",
            "--release",
            "11",
            "-encoding",
            "UTF-8",
            "-cp",
            JAR,
            "-d",
            directory,
            SRC / "Vision.java",
            SRC / "Dynamics.java",
            SRC / "Net.java",
            SRC / "Temporal.java",
            SRC / "WindowPolicy.java",
            SRC / "FaceImport.java",
            HERE / "FaceImportTest.java",
            HERE / "VisionTest.java",
            HERE / "WindowTest.java",
        ],
        check=True,
    )
    for test in ("WindowTest", "FaceImportTest", "VisionTest"):
        subprocess.run(
            [
                JDK / "java.exe",
                "-cp",
                os.pathsep.join(map(str, (JAR, directory))),
                "org.paracue.beta." + test,
                directory,
            ],
            cwd=ROOT,
            check=True,
        )


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("run.py VIDEO_1 VIDEO_2")
    with tempfile.TemporaryDirectory() as folder:
        fixtures(Path(folder), sys.argv[1:])
        check(Path(folder))
