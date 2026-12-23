"""Compare the Java port against desktop sherpa-onnx, Silero and prosody on local audio."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from emotionscope.analysis import valence
from emotionscope.audio.models import VAD, Recognizer, load_vad, rms, voiced_features
from emotionscope.audio.pipeline import Audio
from emotionscope.audio.speakers import load_speakers, unit
from emotionscope.vision import dynamics

ROOT = Path(__file__).resolve().parents[2]
JDK = Path(os.environ["JAVA_HOME"]) / "bin"
JAR = ROOT / ".dev/pyfeat-apk/win.jar"
SRC = ROOT / "android/src/org/paracue/beta"


class Registry:
    def get(self, n):
        return ROOT / "models" / n


def run(tmp, waves):
    reg = Registry()
    recognizer = Recognizer(reg)
    vad = load_vad(reg)
    speakers = load_speakers(reg)
    refs = []
    rng = np.random.default_rng(342)
    times = np.arange(26, dtype=int) * 200
    x = rng.uniform(0.01, 0.9, (26, 1108)).astype("f")
    deep = dynamics.predict(x, times, dynamics.weights())
    v = rng.uniform(0.01, 0.9, 108)
    a = rng.uniform(0.01, 0.9, 28)
    score = valence.score(v[:64], v[64:], a, "真好啊，我很开心，谢谢你！")
    arrays = [
        x,
        deep,
        v,
        a,
        *[score["branches"][k] for k in ["V", "A", "T", "AT"]],
        score["baseline"],
        score["adjusted"],
    ]
    np.concatenate([np.asarray(r).ravel() for r in arrays]).astype("<f4").tofile(
        tmp / "ref"
    )
    for j, filename in enumerate(waves):
        x = np.frombuffer(
            subprocess.check_output(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-i",
                    filename,
                    "-t",
                    "12",
                    "-ar",
                    "16000",
                    "-ac",
                    "1",
                    "-f",
                    "f32le",
                    "-",
                ]
            ),
            "<f4",
        ).copy()
        path = tmp / str(j)
        x.tofile(path)
        for follow in (False, True):
            req = SimpleNamespace(
                backend="cpu",
                modules=(
                    "audio.expression",
                    "speech.text",
                    "audio.vad",
                    "audio.prosody",
                ),
                mode="live",
                follow_player=follow,
            )
            pool = SimpleNamespace(registry=reg, vad=vad, speech=recognizer)
            pipeline = Audio(pool, req, speakers=load_speakers(reg))
            evt = (
                pipeline.step(SimpleNamespace(us=0, ms=0, gap=False, value=x))
                + pipeline.finish()
            )
            emotions = {
                (e.start, e.end): e.data.get("label", "unknown")
                for e in evt
                if e.topic == "audio.expression"
            }
            transcript = [
                "\t".join(
                    [
                        str(e.start),
                        str(e.end),
                        e.data.get("speaker_id", "-"),
                        emotions.get((e.start, e.end), "unknown"),
                        e.data["text"],
                    ]
                )
                for e in evt
                if e.topic == "speech.text"
            ]
            (tmp / (str(j) + (".follow" if follow else ".live") + ".pc")).write_text(
                "\n".join(transcript), encoding="utf8"
            )
        pred = recognizer(x)
        v = unit(speakers.extract(x))
        blocks = x[: len(x) // 512 * 512].reshape(-1, 512)
        detector = VAD(vad)
        features = np.array(
            [
                [
                    detector(a),
                    rms(a),
                    *voiced_features(blocks[max(0, i - 1) : i + 1].ravel()),
                ]
                for i, a in enumerate(blocks)
            ],
            float,
        )
        refs.append((path, pred, v, features))
    java = [
        "Vision",
        "Dynamics",
        "Net",
        "Temporal",
        "Sound",
        "SpeechModels",
        "Speakers",
        "Speech",
        "Valence",
    ]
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
            tmp,
            *[SRC / (j + ".java") for j in java],
            ROOT / "android/tests/SpeechTest.java",
        ],
        check=True,
    )
    subprocess.run(
        [
            JDK / "java.exe",
            "-cp",
            str(JAR) + os.pathsep + str(tmp),
            "org.paracue.beta.SpeechTest",
            tmp / "ref",
            *[r[0] for r in refs],
        ],
        check=True,
        cwd=ROOT,
        stdout=subprocess.PIPE,
    )
    print((tmp / "ref.stats").read_text())
    for path, p, v, f in refs:
        for mode in (".live", ".follow"):
            java = Path(str(path) + mode).read_text(encoding="utf8").splitlines()
            pc = Path(str(path) + mode + ".pc").read_text(encoding="utf8").splitlines()
            eq = [
                sum(
                    a.split("\t")[k] == b.split("\t")[k]
                    for a, b in zip(java, pc, strict=False)
                )
                for k in range(5)
            ]
            print(path.name, mode, "JVM,PC", len(java), len(pc), "matches", eq)
            assert len(java) == len(pc) and all(q == len(pc) for q in eq[:3])
        raw = np.fromfile(str(path) + ".metrics", "<f")
        metrics = raw[192:].reshape(-1, 4)
        lang, label, event, text, timestamps = (
            Path(str(path) + ".txt").read_text(encoding="utf8").split("\n")
        )
        refms = [round(1000 * t) for t in p["timestamps"]]
        assert lang == p["language"] and label == p["label"] and [event] == p["events"]
        assert (
            v @ raw[:192] > 0.999
            and np.nanmax(np.abs(f[:, 0] - metrics[:, 0])) < 0.00001
        )
        print(
            path.name,
            lang == p["language"],
            label == p["label"],
            [event] == p["events"],
            text == p["text"],
            json.loads(timestamps) == refms,
            "CAM",
            round(float(v @ raw[:192]), 6),
            "max",
            np.nanmax(np.abs(f - metrics), axis=0),
        )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(tmp), sys.argv[1:])
