# SPDX-FileCopyrightText: 2026 RoboParty
# SPDX-License-Identifier: GPL-3.0-only

"""Render a review copy from saved camera pairs. No policy or model is loaded."""

import json
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from rua.panel import font


def replay(run, out):
    if not any(run.glob("rgb-*.jpg")):
        raise ValueError("No camera frames found. Run examples.pads with --record.")
    result = json.loads((run / "result.json").read_text(encoding="utf8"))
    events = [
        json.loads(s)
        for s in (run / "events.jsonl").read_text(encoding="utf8").splitlines()
        if s.strip()
    ]
    t0 = next(x["t"] for x in events if x["event"] == "connected")
    ticks = np.atleast_2d(np.loadtxt(run / "ticks.csv", delimiter=","))
    actions = {x["id"]: x for x in events if x["event"] == "decision"}
    goal = result["goal"].split("order: ")[1].split(".")[0].replace(", then ", "  /  ")
    dest = out / (run.name + ".mp4")
    cmd = [
        "ffmpeg",
        "-nostdin",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        "960x624",
        "-r",
        "5",
        "-i",
        "pipe:0",
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "17",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(dest),
    ]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE) as proc:
        for path in sorted(run.glob("rgb-*.jpg")):
            n = int(path.stem.split("-")[1]) - 1
            tm = n / 50
            stage = Image.new("RGB", (960, 624), "#101d29")
            g = ImageDraw.Draw(stage)
            with Image.open(path) as camera:
                stage.paste(camera, (0, 64))

            def title(x, y, s, size=18, color="#e6eff9", g=g):
                g.text((x, y), s, font=font(size), anchor="lm", fill=color)

            active = [e for e in events if e["t"] <= t0 + tm]
            if any(e["event"] == "steer" for e in active):
                goal = "UPDATED   /   " + result["correction"].split("Press only ")[
                    1
                ].split(".")[0].replace(", then ", "  /  ")
            title(18, 32, "RUA     /     " + run.name, 20, "#84e7c6")
            title(283, 32, goal, 18)
            title(800, 32, f"{tm:5.1f} s", 20, "#aecfea")
            state = "OBSERVE"
            msg = "Waiting for a decision"
            a = None
            for e in active:
                kind = e["event"]
                if kind in (
                    "connecting",
                    "connected",
                    "ready",
                    "cancel",
                    "steer",
                    "induced_eof",
                ):
                    state = kind.upper()
                if kind == "dispatch":
                    state = "MOVING"
                    a = actions[e["id"]]
                    msg = (
                        a["name"].upper()
                        + ("   " + str(tuple(a["xy"])) if a["xy"] else "")
                        + f"     /     {a['delay_ms']:.0f} ms"
                    )
                if kind == "receipt":
                    a = None
                    state = e["result"].upper()
                    msg = actions[e["id"]]["name"].upper() + "     /     " + e["detail"]
            if a and a["xy"]:
                x, y = a["xy"]
                y += 64
                g.ellipse((x - 13, y - 13, x + 13, y + 13), outline="#162334", width=5)
                g.ellipse((x - 12, y - 12, x + 12, y + 12), outline="white", width=2)
            title(18, 582, state, 19, "#8fbde0")
            title(234, 582, msg)
            if n and ticks[n - 1, 6]:
                title(808, 582, "CONTACT", 18, "#ffbe6e")
            proc.stdin.write(stage.tobytes())
        proc.stdin.close()
        if proc.wait():
            raise RuntimeError("video encoding failed")


if __name__ == "__main__":
    target = Path("artifacts/replay")
    target.mkdir(exist_ok=True, parents=True)
    for name in sys.argv[1:]:
        replay(Path("runs") / name, target)
