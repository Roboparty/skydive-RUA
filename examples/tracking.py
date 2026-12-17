# SPDX-License-Identifier: GPL-3.0-only
"""Bounded, observation-only tracking for Cartesian simulation programs."""

from collections import deque

import numpy as np


def closest(objects, xy, radius):
    if not np.isfinite(xy).all():
        raise ValueError("non-finite target")
    choices = sorted((np.linalg.norm(obj[0] - xy), k) for k, obj in objects.items())
    if (
        not choices
        or choices[0][0] > radius
        or (len(choices) > 1 and choices[1][0] - choices[0][0] < 0.009)
    ):
        return None
    return choices[0][1]


class Binding:
    def __init__(self, index, key, obj, goal):
        self.index = index
        self.key = key
        self.pos, self.height, self.desc = obj
        self.goal = goal.copy()

    def offset(self, objects):
        if self.key not in objects:
            return None
        point, height, desc = objects[self.key]
        if (
            not np.isfinite(desc).all()
            or abs(height - self.height) > 0.01
            or desc @ self.desc < 0.72
        ):
            raise ValueError("target appearance changed")
        delta = point - self.pos
        if not np.isfinite(delta).all() or np.linalg.norm(delta) > 0.035:
            raise ValueError("target moved outside tracking window")
        return delta


class TargetHistory:
    """Bind a pixel or metric position to a unique RGB-D track at source time."""

    def __init__(self):
        self.tick = -1
        self.frames = deque(maxlen=150)
        self.objects = {}
        self.bindings = {}
        self.active = None

    def observe(self, scene, tick):
        if tick <= self.tick:
            raise ValueError("non-monotone observation")
        self.tick = tick
        self.objects = {
            k: (obj["xy"].copy(), obj["h"], obj["desc"].copy())
            for k, obj in scene.tracks.items()
            if obj["t"] == tick
            and 0.006 < obj["h"] < 0.098
            and np.isfinite(obj["xy"]).all()
            and np.isfinite(obj["desc"]).all()
        }
        self.frames.append((tick, self.objects))

    def program(self, ops, source, kin, eye):
        """Claim one batch per executor. Finish or cancel it before claiming the next."""
        from .primitives import Program

        result = Program(ops, history=self)
        self.begin(result.ops, source, kin.world, np.asarray(eye), kin.TABLE)
        return result

    def begin(self, ops, source, world, eye, table):
        self.active = None
        self.bindings = {}
        objects = next((o for t, o in reversed(self.frames) if t == source), None)
        if objects is None:
            raise ValueError("unknown or expired observation")
        if eye.shape != (3,) or not np.isfinite(eye).all() or not eye[2] > table + 0.10:
            raise ValueError("invalid head camera position")
        for i, row in enumerate(ops):
            op, *args = row
            if op not in ("pixel", "xy"):
                continue
            pixel = op == "pixel"
            raw = world(*args) if pixel else np.array(args) * 0.001
            # Project every visible center to the plane used by the pixel tool.
            centers = {}
            for key, (pt, h, _) in objects.items():
                center = (
                    pt
                    if not pixel
                    else eye[:2]
                    + (pt - eye[:2]) * (eye[2] - table) / (eye[2] - table - h)
                )
                centers[key] = (center,)
            key = closest(centers, raw, 0.030 if pixel else 0.014)
            if key is None:
                continue
            obj = objects[key]
            goal = obj[0] if pixel else raw
            if np.linalg.norm(goal - raw) <= 0.045:
                self.bindings[i] = Binding(i, key, obj, goal)

    def commit(self, index, raw, log, tick):
        self.active = None
        anchor = self.bindings.get(index)
        if anchor is None:
            return raw
        if tick != self.tick:
            raise ValueError("missing current observation")
        change = anchor.offset(self.objects)
        if change is None:
            raise ValueError("target not visible at dispatch")
        goal = anchor.goal + change
        if np.linalg.norm(goal - raw) > 0.045:
            raise ValueError("correction exceeds bound")
        self.active = anchor
        log["bind"] = {"key": anchor.key, "raw": raw.tolist(), "goal": goal.tolist()}
        return goal

    def refine(self, servo, state, tick, log, kin):
        """Blend a small endpoint shift into the unexecuted suffix only."""
        b = self.active
        n = len(servo.remaining)
        if b is None or n < 9 or tick % 3 or tick != self.tick:
            return
        side = servo.side
        qk = side + "_arm_joint_state"
        q, p, r = kin.measured(servo.remaining[-1], side)
        if min(p[2], kin.measured(state, side)[1][2]) < kin.TABLE + 0.06:
            return
        change = b.offset(self.objects)
        if change is None:
            log["occluded"] = b.key
            return
        delta = b.goal + change - p[:2]
        distance = np.linalg.norm(delta)
        if distance < 0.002:
            return
        step = delta * min(1.0, 0.004 / distance)
        updated = p.copy()
        updated[:2] += step
        try:
            dq = kin.ik(side, q, updated, r, local=True) - q
        except ValueError:
            log["skipped"] = "ik"
            return
        prev, last, _ = kin.measured(servo.cmd, side)
        path = []
        for j, cmd in enumerate(servo.remaining):
            u = min(1.0, (j + 1) / (n - 3))
            original = np.array(cmd[qk])
            sol = original + u * u * (3 - 2 * u) * dq
            point, _ = kin.fk(side, sol)
            expected = (
                kin.fk(side, original)[0] + np.r_[u * u * (3 - 2 * u) * step, 0.0]
            )
            if (
                not np.isfinite(sol).all()
                or not np.isfinite(expected).all()
                or abs(sol[-1]) > 3.14
                or np.max(abs(sol - prev)) > 0.0611
                or np.linalg.norm(point - last) > 0.010
                or np.linalg.norm(point - expected) > 0.0025
                or not (
                    -0.53 < point[0] < 0.53
                    and -0.46 < point[1] < 0.25
                    and kin.TABLE + 0.04 < point[2] < 1.15
                )
            ):
                log["skipped"] = "trajectory"
                return
            path.append({**cmd, qk: sol.tolist()})
            prev, last = sol, point
        servo.remaining = path
        log["refine"] = {"key": b.key, "delta": step.tolist()}
