"""Run the SDK 35 host checks from the local Robolectric cache."""

import os
import subprocess
import tempfile
import zipfile
from pathlib import Path

TESTS = Path(__file__).resolve().parent
APP = TESTS.parent
WORK = APP.parent / ".dev/android-beta"
REPO = WORK / "repo"
JDK = Path(os.environ["JAVA_HOME"]) / "bin"
SDK = Path(os.environ["ANDROID_HOME"])
AAPT = SDK / "build-tools/35.0.0/aapt2.exe"


def run(*cmd):
    subprocess.run(cmd, cwd=WORK, check=True)


def check(tmp):
    sdk = REPO / "org/robolectric/android-all/15-robolectric-12650502"
    if not (sdk / "android-all-15-robolectric-12650502.jar").exists():
        raise SystemExit(
            "Resolve android/tests/pom.xml into .dev/android-beta/repo first"
        )
    jars = [tmp]
    for lib in (
        "native.jar",
        "monitor-1.7.2.aar.jar",
        "espresso-idling-resource-3.6.1.aar.jar",
    ):
        if (WORK / lib).exists():
            jars.append(WORK / lib)
    jars.extend(
        p for p in REPO.rglob("*.jar") if "maven-dependency-plugin" not in p.parts
    )
    for aar in [WORK / "onnxruntime-android-qnn-1.29.0.aar", *REPO.rglob("*.aar")]:
        target = tmp / (aar.name + ".jar")
        if any(p.name == target.name for p in jars):
            continue
        with zipfile.ZipFile(aar) as z:
            target.write_bytes(z.read("classes.jar"))
        jars.append(target)
    cp = os.pathsep.join(map(str, jars))
    run(AAPT, "compile", "--dir", APP / "res", "-o", tmp / "res.zip")
    run(
        AAPT,
        "link",
        "-I",
        SDK / "platforms/android-35/android.jar",
        "--manifest",
        APP / "AndroidManifest.xml",
        "--java",
        tmp,
        "-o",
        tmp / "res.apk",
        tmp / "res.zip",
    )
    run(
        JDK / "javac.exe",
        "--release",
        "11",
        "-encoding",
        "UTF-8",
        "-cp",
        cp,
        "-d",
        tmp,
        *(APP / "src").rglob("*.java"),
        tmp / "org/paracue/beta/R.java",
        TESTS / "AppSmoke.java",
    )
    run(
        JDK / "java.exe",
        "-cp",
        cp,
        "-Drobolectric.usePreinstrumentedJars=false",
        f"-Drobolectric.dependency.dir={sdk}",
        "-Drobolectric.offline=true",
        "org.junit.runner.JUnitCore",
        "org.paracue.beta.AppSmoke",
    )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=WORK) as folder:
        check(Path(folder))
