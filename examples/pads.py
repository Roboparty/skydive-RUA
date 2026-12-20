# SPDX-FileCopyrightText: 2026 RoboParty
# SPDX-License-Identifier: GPL-3.0-only

"""Independent simulated 3-axis stage. Only the evaluator reads button displacement."""

import argparse
import json
import math
import threading
import time
import uuid

import mujoco as mj
import numpy as np
from PIL import Image

from rua import Control, Plane, Policy, Profile, Skydive, VisionChat

from .color import ColorBackend

PROFILE = Profile(
    ("overhead", "side"),
    (
        Control("down", "DOWN   /   lower Z"),
        Control("up", "UP   /   raise Z"),
        Control("left", "X -   10 mm"),
        Control("right", "X +   10 mm"),
        Control("away", "Y +   10 mm"),
        Control("near", "Y -   10 mm"),
    ),
    "The small black tool with a white rim is the robot tip. Top view is fixed, +X right and +Y up. Click an exact position in the overhead view to move horizontally to that position. This does not lower the tip. DOWN moves vertically down, UP lifts. Horizontal travel is rejected until raised. A click is just one primitive. Trust contact only in executor receipts. No macros.",
    ("overhead",),
    max_age=1.8,
    action_timeout=4,
)
COLORS = {
    "RED": ".94 .04 .03",
    "BLUE": ".035 .31 .94",
    "GREEN": ".04 .68 .32",
    "YELLOW": "1 .65 .025",
}
HEIGHT = 0.93
TOP = 0.065
FOV = 42


def world(seed):
    rng = np.random.default_rng(seed)
    labels = list(COLORS)
    rng.shuffle(labels)
    parts = []
    for i, (x, y) in enumerate(
        [(-0.182, 0.128), (0.182, 0.128), (-0.182, -0.128), (0.182, -0.128)]
    ):
        x, y = np.array([x, y]) + rng.uniform(-0.038, 0.038, size=2)
        name = labels[i]
        parts.append(f"""
        <geom type="cylinder" pos="{x} {y} .028" size=".076 .015" rgba=".095 .15 .22 1"/>
        <geom type="cylinder" pos="{x} {y} .044" size=".070 .002" rgba=".65 .72 .76 1"/>
        <body name="{name}" pos="{x} {y} .054">
          <joint axis="0 0 1" type="slide" range="-.012 0" stiffness="270" damping="6" />
          <geom type="cylinder" name="pad_{name}" size=".061 .011" mass=".08" rgba="{COLORS[name]} 1" contype="2" conaffinity="1"/>
        </body>""")
    xml = f"""<mujoco>
      <option timestep=".002" gravity="0 0 0" integrator="implicitfast" cone="elliptic"/>
      <visual><global offwidth="576" offheight="576"/><quality offsamples="2"/><headlight ambient=".43 .43 .43" diffuse=".33 .33 .33" specular=".07 .07 .07"/></visual>
      <default><geom contype="0" conaffinity="0" friction=".5 .005 .0001"/><joint limited="true"/></default>
      <worldbody>
        <light pos="-.6 -.3 1.4" dir=".42 .21 -1" diffuse=".52 .52 .52" castshadow="true"/>
        <camera name="overhead" pos="0 0 {HEIGHT}" fovy="{FOV}"/>
        <camera name="side" pos="0 -.83 .41" xyaxes="1 0 0 0 .398 .917" fovy="52"/>
        <geom type="plane" size="2 2 .05" rgba=".045 .071 .105 1"/>
        <geom type="box" pos="0 0 .009" size=".323 .26 .009" rgba=".25 .33 .42 1"/>
        {"".join(parts)}
        <body name="stage" pos="0 0 .126">
          <joint type="slide" axis="1 0 0" range="-.293 .293" damping="29"/>
          <joint type="slide" axis="0 1 0" range="-.235 .235" damping="29"/>
          <joint type="slide" axis="0 0 1" range="-.075 .001" damping="20"/>
          <geom type="cylinder" size=".012 .035" pos="0 0 .037" rgba=".72 .75 .78 1" mass=".18"/>
          <geom type="cylinder" size=".018 .008" pos="0 0 .072" rgba=".94 .97 .99 1" mass=".01"/>
          <geom type="cylinder" size=".0135 .003" pos="0 0 .082" rgba=".011 .02 .034 1" mass=".01"/>
          <geom name="tip" type="sphere" size=".011" mass=".025" rgba=".035 .04 .045 1" contype="1" conaffinity="2"/>
        </body>
      </worldbody>
    </mujoco>"""
    return mj.MjModel.from_xml_string(xml)


def mapping(size):
    factor = 2 * (HEIGHT - TOP) * math.tan(math.radians(FOV / 2)) / size
    offset = factor * (size - 1) * 0.5
    return Plane(
        ((factor, 0, -offset), (0, -factor, offset), (0, 0, 1)),
        (-0.285, 0.285, -0.228, 0.228),
    )


class Judge:
    def __init__(self, m, required):
        self.required = required
        self.edges = []
        self.last = None
        self.contact = set()
        self.j = {k: m.body(k).jntadr[0] for k in COLORS}

    def step(self, d):
        down = next((k for k, j in self.j.items() if d.qpos[j] < -0.005), None)
        if down and not self.last:
            self.edges.append({"key": down, "sim": round(d.time, 4)})
        if down is not None or all(d.qpos[j] > -0.002 for j in self.j.values()):
            self.last = down

    def verdict(self, d):
        return (
            [r["key"] for r in self.edges] == self.required
            and d.qpos[-1] > -0.003
            and not self.last
        )


class Stage:
    def __init__(self, policy, d):
        self.pi = policy
        self.d = d
        self.action = None
        self.goal = np.zeros(3)
        self.H = mapping(480)
        self.reached = False
        self.stop_count = 0

    def report(self, outcome, note):
        self.pi.feedback(self.action.id, outcome, note)
        self.action = None

    def tick(self):
        d = self.d
        p = d.qpos[-3:]
        if self.action and not self.pi.valid(self.action.id):
            self.goal = p.copy()
            self.report("cancelled", "motion stopped")
            self.stop_count += 1
        if not self.action:
            a = self.pi.poll()
            if a:
                self.action = a
                self.contact = False
                if a.name == "done":
                    self.report("completed", "operator finished")
                    return
                g = p.copy()
                try:
                    if a.name in ("up", "down"):
                        g[2] = 0 if a.name == "up" else -0.065
                    elif p[2] < -0.01:
                        raise ValueError("horizontal motion blocked while lowered")
                    elif a.name == "point":
                        g[:2] = self.H.project(a.xy)
                    else:
                        g[:2] += {
                            "left": (-0.01, 0),
                            "right": (0.01, 0),
                            "away": (0, 0.01),
                            "near": (0, -0.01),
                        }[a.name]
                    if abs(g[0]) > 0.286 or abs(g[1]) > 0.229:
                        raise ValueError("outside stage")
                except (ValueError, KeyError) as e:
                    self.report("rejected", str(e))
                    return
                self.src = p.copy()
                self.to = g
                self.begin = d.time
                self.duration = max(0.38, np.linalg.norm(g - p) / 0.40)
        if self.action:
            a = self.action
            u = min(1.0, (d.time - self.begin) / self.duration)
            self.goal = self.src + (self.to - self.src) * (u * u * (3 - 2 * u))
            # Generic probe contact, no object ID, score or position.
            self.contact |= d.ncon > 0
            if u >= 1 and d.time - self.begin >= self.duration + 0.17:
                if a.name == "down":
                    self.report(
                        "completed" if self.contact else "failed",
                        "contact" if self.contact else "no contact",
                    )
                else:
                    self.report(
                        "completed"
                        if np.linalg.norm(p - self.to) < 0.0035
                        else "failed",
                        "motion settled",
                    )
        d.qfrc_applied[-3:] = np.clip(
            (self.goal - p) * 1800 - d.qvel[-3:] * 11, -27, 27
        )

    def telemetry(self):
        p = self.d.qpos[-3:] * 1000
        return (
            f"XYZ   {p[0]:+.0f}   {p[1]:+.0f}   {p[2]:+.0f} mm     /     "
            + ("UP" if p[2] > -9 else "LOW")
            + ("     CONTACT" if self.d.ncon else "")
        )


def main(args):
    m = world(args.seed)
    d = mj.MjData(m)
    mj.mj_forward(m, d)
    r = mj.Renderer(m, 480, 480)

    def see():
        cams = {}
        for n in PROFILE.cameras:
            r.update_scene(d, camera=n)
            cams[n] = r.render()
        return cams

    if args.preview:
        from rua import Observation
        from rua.panel import board

        board(
            PROFILE,
            Observation(
                0,
                0,
                {k: Image.fromarray(a) for k, a in see().items()},
                "XYZ 0 0 0 mm / UP",
            ),
            "READY",
            1,
            "No motion yet",
        )[0].save(args.preview)
        r.close()
        return
    required = args.order.upper().split(",")
    if not all(c in COLORS for c in required):
        raise ValueError("unknown task")
    task = (
        "Press the spring pads in this exact order: "
        + ", then ".join(required)
        + ". Use the tip, touch each exactly once and no other pad. Lift clear after the last press, then click Finish task."
    )
    revised = args.retarget.upper().split(",") if args.retarget else []
    if any(c not in COLORS for c in revised):
        raise ValueError("unknown new task")
    correction = (
        (
            "Replace the entire goal now. Ignore the previous order. Press only "
            + ", then ".join(revised)
            + ". Touch each once, lift clear, then click Finish task."
        )
        if revised
        else ""
    )
    changed = False
    judge = Judge(m, revised or required)
    from dataclasses import replace

    voice = None
    if args.voice_wav:
        if args.provider != "skydive" or not revised:
            raise ValueError(
                "--voice-wav requires Skydive and --retarget for the judge"
            )
        from rua.voice import Voice, read_wav

        blocks = read_wav(args.voice_wav)
        voice = Voice()
        correction = (
            "Apply the latest spoken color order instead of the original order."
        )
    backend = (
        Skydive(
            use_codex_login=args.use_codex_login,
            audio_output=voice.receive if voice else None,
        )
        if args.provider == "skydive"
        else ColorBackend()
        if args.provider == "local"
        else VisionChat(timeout=args.vision_timeout)
    )
    print(f"Backend: {type(backend).__name__} | run: {args.name}", flush=True)
    prof_kw = {"patch_threshold": args.patch_threshold}
    if args.max_age is not None:
        prof_kw["max_age"] = args.max_age
    if args.inference_timeout is not None:
        prof_kw["inference_timeout"] = args.inference_timeout
    if args.action_timeout is not None:
        prof_kw["action_timeout"] = args.action_timeout
    pi = Policy(
        replace(PROFILE, **prof_kw),
        backend=backend,
        record=args.record,
    )
    stage = Stage(pi, d)
    pi.reset(task, args.name)
    folder = pi.log.folder

    voice_thread = None
    sent_blocks = 0

    def play_instruction():
        # The expected colors are held by Judge. No transcript enters the model prompt.
        nonlocal sent_blocks
        start = time.monotonic()
        try:
            for i, block in enumerate(blocks):
                if pi.stop_event.wait(max(0, start + i * 0.02 - time.monotonic())):
                    return
                if not voice.push(pi, block):
                    raise RuntimeError("audio unavailable")
                sent_blocks += 1
            if not voice.finished.is_set() or not pi.paused or pi.refresh_on_resume:
                raise RuntimeError("missing or interrupted voice turn")
            pi.hint(correction + " Start from the current position.")
            pi.resume()
        except Exception as exc:  # noqa: BLE001
            pi.log("voice_failure", kind=type(exc).__name__)
            pi.stop()

    def capture(n):
        ts = time.monotonic()
        cams = see()
        pi.submit(n, cams, stage.telemetry(), captured=ts)
        if args.record and n % 10 == 1:
            Image.fromarray(np.hstack(tuple(cams.values()))).save(
                folder / f"rgb-{n:06}.jpg", quality=90
            )

    capture(0)
    deadline = time.monotonic() + 37
    while (
        not pi.connected.wait(0.05)
        and not pi.stop_event.is_set()
        and time.monotonic() < deadline
    ):
        pass
    t0 = time.monotonic()
    n = 0
    rows = []
    done = False
    elapsed = 0.0
    try:
        if not pi.connected.is_set():
            logs = [
                json.loads(s)
                for s in (folder / "events.jsonl")
                .read_text(encoding="utf8")
                .splitlines()
            ]
            error = next(
                (e["message"] for e in reversed(logs) if e["event"] == "error"),
                "No session. Check network, account access and events.jsonl.",
            )
            raise RuntimeError(error)
        while not pi.stop_event.is_set() and (time.monotonic() - t0) < args.limit:
            if voice and pi.needs_instruction:
                pi.stop()
                break
            if (folder / "STOP").exists():
                pi.stop()
                break
            if n % 5 == 0:
                capture(n + 1)
            if (
                correction
                and not changed
                and stage.action
                and (voice or d.time - stage.begin > 0.18)
            ):
                if voice:
                    voice_thread = threading.Thread(
                        target=play_instruction, daemon=True
                    )
                    voice_thread.start()
                else:
                    pi.steer(correction)
                changed = True
            stage.tick()
            for _ in range(10):
                mj.mj_step(m, d)
                judge.step(d)
            n += 1
            rows.append(
                [n, time.monotonic() - t0, d.time, *d.qpos[-3:], int(d.ncon > 0)]
            )
            if n % 100 == 0:
                print("tick", n, pi.phase, stage.telemetry(), flush=True)
            if pi.actions > 0 and pi.phase == "STOPPED":
                break
            time.sleep(max(0, t0 + n * 0.02 - time.monotonic()))
        elapsed = time.monotonic() - t0
        done = judge.verdict(d)
    finally:
        pi.close()
        if voice_thread:
            voice_thread.join(1)
        r.close()
    np.savetxt(
        folder / "ticks.csv", rows, delimiter=",", header="tick,wall,sim,x,y,z,contact"
    )
    result = {
        "goal": task,
        "provider": args.provider,
        "correction": correction,
        "changed": changed,
        **(
            {"voice_blocks_queued": sent_blocks, "judge_order": revised}
            if voice
            else {}
        ),
        "stopped_actions": stage.stop_count,
        "seed": args.seed,
        "elapsed": elapsed,
        "sim": d.time,
        "contacts": judge.edges,
        "passed": bool(done),
        "finished_by_model": any(
            pi.accepted.get(x["id"], (None,))[0] == "completed"
            for x in [
                json.loads(s)
                for s in (folder / "events.jsonl")
                .read_text(encoding="utf8")
                .splitlines()
            ]
            if x["event"] == "decision" and x["name"] == "done"
        ),
        "retracted": bool(d.qpos[-1] > -0.003),
        "moves": pi.actions,
    }
    (folder / "result.json").write_text(json.dumps(result, indent=2), encoding="utf8")
    print(folder, result)
    if not (result["passed"] and result["finished_by_model"]):
        raise SystemExit(1)


def cli(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--use-codex-login",
        action="store_true",
        help="Use your existing Codex login for Skydive only",
    )
    ap.add_argument("--name", default="pad-" + uuid.uuid4().hex[:10])
    ap.add_argument("--order", default="red,blue")
    ap.add_argument("--seed", type=int, default=23)
    ap.add_argument("--preview")
    ap.add_argument(
        "--provider", default="local", choices=["local", "vision", "skydive"]
    )
    ap.add_argument(
        "--record",
        action="store_true",
        help="also save camera pairs and decision panels",
    )
    ap.add_argument(
        "--voice-wav",
        help="Stream a short PCM WAV during the first move. --retarget is judge-only.",
    )
    ap.add_argument("--retarget", help="replace instruction mid-motion")
    ap.add_argument("--patch-threshold", type=float)
    ap.add_argument("--max-age", type=float)
    ap.add_argument("--inference-timeout", type=float)
    ap.add_argument("--action-timeout", type=float)
    ap.add_argument("--vision-timeout", type=float)
    ap.add_argument("--limit", type=float, default=85)
    main(ap.parse_args(argv))


if __name__ == "__main__":
    cli()
