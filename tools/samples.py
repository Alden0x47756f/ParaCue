"""Generate deterministic local fixtures. No camera, screen or user media."""

from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / ".dev/samples"


def media(name, *args):
    OUT.mkdir(exist_ok=True, parents=True)
    subprocess.run(
        ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", *map(str, args), OUT / name],
        check=True,
    )


def make(short=True):
    lav = ["-f", "lavfi", "-i"]
    media(
        "silent.mp4",
        *lav,
        "testsrc2=s=320x180:r=25:d=2",
        "-an",
        "-c:v",
        "libx264",
        "-g",
        "100",
        "-pix_fmt",
        "yuv420p",
    )
    media("quiet.wav", *lav, "anullsrc=r=48000:cl=stereo:d=2")
    media("tone.flac", *lav, "sine=frequency=220:sample_rate=48000:duration=2")
    media(
        "offset.mkv",
        *lav,
        "testsrc2=s=192x108:r=20:d=2",
        "-itsoffset",
        "0.375",
        *lav,
        "sine=frequency=440:sample_rate=16000:duration=1",
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-c:v",
        "libx264",
        "-c:a",
        "pcm_s16le",
    )
    media(
        "two-tracks.mp4",
        "-i",
        OUT / "silent.mp4",
        "-i",
        OUT / "tone.flac",
        *lav,
        "sine=frequency=320:sample_rate=48000:duration=2",
        "-map",
        "0:v",
        "-map",
        "1:a",
        "-map",
        "2:a",
        "-c:v",
        "copy",
        "-c:a",
        "aac",
    )
    d = 12 if short else 600
    media(
        f"vfr-{d}.mkv",
        *lav,
        f"color=black:s=96x54:r=30:d={d}",
        *lav,
        rf"aevalsrc=if(lt(mod(t\,2)\,0.080)\,0.8*sin(2*PI*800*t)\,0):s=16000:d={d}",
        "-vf",
        r"drawbox=x=0:y=0:w=iw:h=ih:color=white:t=fill:enable='lt(mod(t,2),0.08)',select='not(mod(n,3))*lt(mod(n,60),30)+not(mod(n,2))*gte(mod(n,60),30)'",
        "-fps_mode",
        "vfr",
        "-c:v",
        "libx264",
        "-threads",
        "2",
        "-g",
        "90",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "pcm_s16le",
    )
    src = ROOT / ".dev/feat/feat/tests/data/single_face.mp4"
    zh = ROOT / ".dev/sense/test_wavs/zh.wav"
    if src.is_file() and zh.is_file():
        media(
            "中文 访谈样片.mp4",
            "-stream_loop",
            "2",
            "-i",
            src,
            "-i",
            zh,
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-ar",
            "44100",
            "-shortest",
        )
    return OUT


if __name__ == "__main__":
    print(make())
    if "--long" in sys.argv:
        make(False)
