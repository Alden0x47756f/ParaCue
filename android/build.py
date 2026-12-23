"""Build the arm64 Android application with JDK 21 and SDK 35 on Windows."""

import hashlib
import json
import os
import secrets
import subprocess
import tempfile
import urllib.request
import zipfile
from pathlib import Path

import onnxruntime
from face_import import generate

import models

SRC = Path(__file__).resolve().parent
ROOT = SRC.parent
OUT = ROOT / "out/android"
CACHE = ROOT / ".dev/android-beta"
JDK = Path(os.environ["JAVA_HOME"]) / "bin"
SDK = Path(os.environ["ANDROID_HOME"])
BUILD = SDK / "build-tools/35.0.0"
ANDROID = SDK / "platforms/android-35/android.jar"
REPO = "https://repo.maven.apache.org/maven2/com/microsoft/onnxruntime/"
AAR = CACHE / "onnxruntime-android-qnn-1.29.0.aar"
QNN = CACHE / "qnn-runtime-2.42.0.aar"
RUNTIMES = [
    (
        AAR,
        REPO + "onnxruntime-android-qnn/1.29.0/",
        "cc4cfd72a47703aee65d8e6ce7448fa7488e3fff6556f9d6d354ec1687347cfd",
    ),
    (
        QNN,
        "https://repo.maven.apache.org/maven2/com/qualcomm/qti/qnn-runtime/2.42.0/",
        "ecb69bd6a7b1be4717ef10805199fb49ec6b60ca3f481d3068ed9605fba91d5b",
    ),
]


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def run(*args):
    subprocess.run(args, check=True)


def build(tmp):
    model = models.FACE
    models.prepare()
    if digest(model) != json.loads(model.with_suffix(".json").read_bytes())["sha256"]:
        raise ValueError("Export hashes do not match")
    recipe = models.OUT / "face.graph"
    generate(model, ROOT / "models/face_multitask_v28.safetensors", recipe)
    for path, url, sha in RUNTIMES:
        if not path.exists():
            urllib.request.urlretrieve(url + path.name, path)
        if digest(path) != sha:
            raise ValueError("Unexpected Android runtime: " + path.name)
    with zipfile.ZipFile(AAR) as archive:
        archive.extract("classes.jar", tmp)
    jar = tmp / "classes.jar"
    classes = tmp / "classes"
    classes.mkdir()
    raw = tmp / "raw.apk"
    resources = tmp / "res.zip"
    run(BUILD / "aapt2.exe", "compile", "--dir", SRC / "res", "-o", resources)
    run(
        BUILD / "aapt2.exe",
        "link",
        "-I",
        ANDROID,
        "--manifest",
        SRC / "AndroidManifest.xml",
        "--java",
        tmp,
        "-o",
        raw,
        resources,
    )
    run(
        JDK / "javac.exe",
        "-encoding",
        "UTF-8",
        "--release",
        "11",
        "-classpath",
        os.pathsep.join(map(str, [jar, ANDROID])),
        "-d",
        classes,
        *(SRC / "src").rglob("*.java"),
        tmp / "org/paracue/beta/R.java",
    )
    run(
        JDK / "java.exe",
        "-cp",
        BUILD / "lib/d8.jar",
        "com.android.tools.r8.D8",
        "--min-api",
        "33",
        "--lib",
        ANDROID,
        "--output",
        tmp,
        jar,
        *classes.rglob("*.class"),
    )
    with zipfile.ZipFile(raw, "a") as apk, zipfile.ZipFile(AAR) as runtime:
        apk.write(tmp / "classes.dex", "classes.dex")
        with zipfile.ZipFile(QNN) as qnn:
            for name in qnn.namelist():
                if (
                    name.startswith("jni/arm64-v8a/libQnn")
                    and name.endswith(".so")
                    and "Dsp" not in name
                ):
                    apk.writestr(
                        "lib/" + name[4:],
                        qnn.read(name),
                        compress_type=zipfile.ZIP_DEFLATED,
                    )
            apk.writestr("assets/qnn/LICENSE.pdf", qnn.read("LICENSE.pdf"))
        for lib in ("libonnxruntime.so", "libonnxruntime4j_jni.so"):
            apk.writestr("lib/arm64-v8a/" + lib, runtime.read("jni/arm64-v8a/" + lib))
        for path in (
            recipe,
            SRC / "NOTICES.txt",
            models.OUT / "yunet.onnx",
            models.OUT / "sface.int8.onnx",
            models.OUT / "conv16.bin",
            *(
                models.OUT / name
                for name in ("deep32.bin", "valence.bin", "speech.bin")
            ),
            *(ROOT / "models" / name for name in models.AUDIO),
            *(
                ROOT / "models" / (name + ".LICENSE")
                for name in ("silero", "sensevoice", "campplus", "pyannote")
            ),
            ROOT / "models/yunet.LICENSE",
            ROOT / "models/sface.LICENSE",
            ROOT / "models/py-feat.LICENSE",
        ):
            apk.write(path, "assets/" + path.name)
        apk.write(ROOT / "LICENSE", "assets/ParaCue.LICENSE")
        for name in ("LICENSE", "ThirdPartyNotices.txt"):
            apk.write(
                Path(onnxruntime.__file__).parent / name, "assets/onnxruntime/" + name
            )
    aligned = tmp / "aligned.apk"
    run(BUILD / "zipalign.exe", "-P", "16", "4", raw, aligned)
    # Kept outside Git. Each checkout creates its own local identity by default.
    key = CACHE / "beta.p12"
    password = CACHE / "beta.pass"
    if not key.exists() and not password.exists():
        password.write_text(secrets.token_urlsafe(32), encoding="ascii")
    if not password.exists():
        raise FileNotFoundError(
            "Place the existing keystore password in .dev/android-beta/beta.pass"
        )
    if not key.exists():
        run(
            JDK / "keytool.exe",
            "-genkeypair",
            "-keystore",
            key,
            "-storepass:file",
            password,
            "-alias",
            "beta",
            "-dname",
            "CN=ParaCue Android Beta",
            "-keyalg",
            "RSA",
            "-validity",
            "3650",
        )
    signer = [JDK / "java.exe", "-jar", BUILD / "lib/apksigner.jar"]
    from xml.etree import ElementTree

    manifest = ElementTree.parse(SRC / "AndroidManifest.xml").getroot()
    version = manifest.attrib["{http://schemas.android.com/apk/res/android}versionName"]
    target = OUT / f"ParaCue-Android-{version}-arm64.apk"
    run(
        *signer,
        "sign",
        "--ks",
        key,
        "--ks-pass",
        "file:" + str(password),
        "--v4-signing-enabled",
        "false",
        "--out",
        target,
        aligned,
    )
    run(*signer, "verify", "--verbose", target)
    run(BUILD / "zipalign.exe", "-c", "-P", "16", "4", target)
    print(target, digest(target))


if __name__ == "__main__":
    CACHE.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=CACHE) as work:
        build(Path(work))
