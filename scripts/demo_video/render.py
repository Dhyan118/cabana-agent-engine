"""Encode one MP4 per scene (stills + in-scene crossfades), then concat and add a silent audio track."""

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent
FR, OUT = ROOT / "frames", ROOT / "scenes"
OUT.mkdir(exist_ok=True)
SCENES = json.loads((ROOT / "scenes.json").read_text())
XF, DIP, BG = 0.6, 0.3, "0x0b1813"
ENC = ["-c:v", "libx264", "-crf", "18", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-r", "30"]


def render(scene: dict) -> Path:
    n = len(scene.get("stills") or [None])
    d = float(scene["dur"])
    seg = (d + (n - 1) * XF) / n
    args, chains = [], []
    for i in range(n):
        args += ["-framerate", "30", "-i", str(FR / f"{scene['id']}_{i}.jpg")]
        chains.append(f"[{i}:v]format=yuv420p,loop=-1:1,trim=duration={seg:.3f},setpts=PTS-STARTPTS,fps=30[v{i}]")
    last = "v0"
    for i in range(1, n):
        off = i * (seg - XF)
        chains.append(f"[{last}][v{i}]xfade=transition=fade:duration={XF}:offset={off:.3f}[x{i}]")
        last = f"x{i}"
    first = scene is SCENES[0]
    chains.append(f"[{last}]fade=t=in:st=0:d={0.8 if first else DIP}:color={BG},"
                  f"fade=t=out:st={d - DIP:.3f}:d={DIP}:color={BG},trim=duration={d}[out]")
    tmp, final = OUT / f"{scene['id']}.tmp.mp4", OUT / f"{scene['id']}.mp4"
    cmd = ["ffmpeg", "-loglevel", "error", "-y", *args, "-filter_complex", ";".join(chains), "-map", "[out]", *ENC, str(tmp)]
    subprocess.run(cmd, check=True)
    os.replace(tmp, final)
    return final


def main(only: list[str]) -> None:
    files = []
    for s in SCENES:
        f = OUT / f"{s['id']}.mp4"
        if not only or s["id"] in only or not f.exists():
            render(s)
            print("rendered", s["id"])
        files.append(f)
    lst = ROOT / "concat.txt"
    lst.write_text("".join(f"file '{f}'\n" for f in files))
    joined = ROOT / "joined.tmp.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(joined)], check=True)
    final = ROOT / "Cabana-Agent-Engine-Demo.tmp.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(joined), "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
                    "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "96k", "-shortest",
                    "-movflags", "+faststart", str(final)], check=True)
    os.replace(final, ROOT.parents[1] / "docs" / "demo.mp4")
    joined.unlink()


main(sys.argv[1:])
