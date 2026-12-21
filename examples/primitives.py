# SPDX-FileCopyrightText: 2026 RoboParty
# SPDX-License-Identifier: GPL-3.0-only
"""A bounded, task-independent instruction set for simulated Cartesian arms."""

import json

import numpy as np

# All spatial values are integer millimetres, durations are simulation ticks.
OPS = {
    "left": (),
    "right": (),
    "down": (),
    "open": (),
    "close": (),
    "home": (),
    "cw": (),
    "ccw": (),
    "remember": ((0, 9999),),
    "match": (),
    "cross": (),
    "wait": ((1, 100),),
    "z": ((3, 240),),
    "xy": ((-529, 529), (-459, 249)),
    "pixel": ((0, 639), (0, 479)),
    "lead": ((-480, 480),),
    "follow": ((3, 240), (4, 40), (-1, 1)),
}


def validate(ops):
    if not isinstance(ops, (tuple, list)) or not 1 <= len(ops) <= 16:
        raise ValueError("expected 1..16 operations")
    result = []
    for row in ops:
        if (
            not isinstance(row, (tuple, list))
            or not row
            or not isinstance(row[0], str)
            or row[0] not in OPS
        ):
            raise ValueError("unknown operation")
        limits = OPS[row[0]]
        if len(row) - 1 != len(limits) or any(
            type(x) is not int or not lo <= x <= hi
            for x, (lo, hi) in zip(row[1:], limits)
        ):
            raise ValueError("invalid operands for " + row[0])
        result.append(tuple(row))
    return tuple(result)


def parse(text):
    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError("duplicate keys")
        return dict(pairs)

    if not isinstance(text, str) or len(text) > 512:
        raise ValueError("length")
    data = json.loads(text, object_pairs_hook=unique)
    if (
        not isinstance(data, dict)
        or set(data) != {"action", "ops"}
        or data["action"] != "run"
    ):
        raise ValueError("expected run and ops")
    return validate(data["ops"])


def follow_samples(start, velocity, height, ticks, gap, desired):
    """One simultaneous velocity / Z / jaw segment. No automatic next action."""
    start = np.asarray(start, dtype=float)
    velocity = np.asarray(velocity, dtype=float)
    validate([["follow", height, ticks, desired]])
    if (
        start.shape != (3,)
        or velocity.shape != (2,)
        or not np.isfinite(np.r_[start, velocity, gap]).all()
    ):
        raise ValueError("invalid state")
    if np.linalg.norm(velocity) > 0.008 or not 0 <= gap <= 1:
        raise ValueError("invalid velocity or gap")
    if np.hypot(np.linalg.norm(velocity), (height * 0.001 - start[2]) / ticks) > 0.009:
        raise ValueError("increase follow duration")
    for k in range(1, ticks + 1):
        a = k / ticks
        yield (
            np.r_[start[:2] + velocity * k, start[2] + a * (height * 0.001 - start[2])],
            gap if desired < 0 else gap + (desired - gap) * a,
        )


class Program:
    def __init__(self, ops, *, optimize_parameters=False, history=None, feedback=None):
        if history is not None and optimize_parameters:
            raise ValueError("choose either live tracking or numerical refinement")
        if feedback is not None and optimize_parameters:
            raise ValueError("feedback already selects motion candidates")
        self.feedback = feedback
        self.history = history
        self.tracking_log = {}
        self.optimize_parameters = optimize_parameters
        self.revisions = []
        self.ops = validate(ops)
        self.index = 0
        self.current = None
        self.start = None
        self.events = []
        self.checked_index = 0
        self.last_tick = -1

    @property
    def tail(self):
        """Name the final primitive only after its path has been planned."""
        return self.current[0] if self.index == len(self.ops) else None

    def step(self, s, scene, state, t, kin):
        """Advance by one tick. Caller enforces lease and aborts on ValueError."""
        measured, ik, fk, world, TABLE = (
            kin.measured,
            kin.ik,
            kin.fk,
            kin.world,
            kin.TABLE,
        )
        if t <= self.last_tick:
            raise ValueError("non-monotone control tick")
        self.last_tick = t
        if s.remaining:
            if (
                self.history is not None
                and self.current
                and self.current[0] in ("xy", "pixel")
            ):
                event = {}
                self.history.refine(s, state, t, event, kin)
                if event:
                    self.tracking_log[t] = event
            return False
        if self.feedback is not None and self.checked_index < self.index:
            self.checked_index = self.index
            self.feedback.completed(s, state, kin, self.current)
        if self.index == len(self.ops):
            return True
        original = self.ops[self.index]
        if self.start is None:
            row = original
            if self.optimize_parameters:
                from .physics import checked, optimize

                candidate = optimize(
                    original, self.ops[self.index + 1 :], s, scene, state, t, kin
                )
                row = validate([checked(original, candidate)])[0]
            self.revisions.append((t, original, row))
        else:
            row = self.current
        op, *args = row
        if self.start is None:
            self.start = t
            self.current = row
            self.events.append((t, row))
        if op == "wait":
            if t - self.start < args[0]:
                return False
        elif op == "remember":
            if args[0] not in scene.catalog:
                raise ValueError("unknown visual id")
            scene.ref = scene.catalog[args[0]]
            scene.selected = None
            scene.motion = None
            scene.match = None
            scene.velocity = None
        elif op == "match":
            m = scene.match
            if (
                m is None
                or not 0 <= t - scene.match_tick <= 5
                or m["score"] < 0.73
                or abs(m["xy"][0]) > 0.5
            ):
                if self.feedback is not None and t - self.start >= 120:
                    raise ValueError("no match yet; observe again before interception")
                if t - self.start > 490:
                    raise ValueError("no confident visible match")
                return False
            scene.target_height = m["h"] * 1000
            scene.selected = m["id"]
            scene.velocity = None
            scene.motion = (np.array(m["xy"]), np.array(m["vel"]), scene.match_tick)
        elif op in ("lead", "cross", "follow"):
            if not s.side or scene.motion is None:
                raise ValueError("select arm and track first")
            q, p, r = measured(state, s.side)
            xy, v, last = scene.motion
            if (
                op == "follow"
                and scene.velocity is not None
                and 0 <= t - scene.velocity[1] <= 60
            ):
                v = scene.velocity[0]
            elif not 0 <= t - last <= 8 or not 0.001 < np.linalg.norm(v) < 0.008:
                raise ValueError("stale or uncertain velocity")
            xy = xy + v * (t - last)
            if op == "lead" and self.feedback is not None:
                self.feedback.intercept(
                    s, state, kin, scene, t, args[0], self.ops[self.index + 1 :]
                )
            elif op == "lead":
                if abs(v[0]) < 0.001:
                    raise ValueError("no X velocity")
                dt = (args[0] * 0.001 - xy[0]) / v[0]
                if not 0 <= dt <= 260:
                    raise ValueError("crossing outside horizon")
                point = xy + v * dt
                if not np.isfinite(point).all():
                    raise ValueError("invalid lead")
                if np.linalg.norm(point - p[:2]) > 0.002:
                    s.start(state, "move_xy", (0, 0), target=point)
            elif op == "cross":
                dx = (p[0] - xy[0]) * np.sign(v[0])
                if dx > 0.005:
                    if t - self.start > 260:
                        raise ValueError("crossing timeout")
                    return False
                if dx < -0.045 or abs(p[1] - xy[1]) > 0.045:
                    raise ValueError("missed crossing")
                scene.velocity = (v.copy(), t)
            else:
                if (
                    self.history is not None
                    and args[2] != 0
                    and p[2] > TABLE + 0.05
                    and 0 <= t - last <= 3
                ):
                    fresh = scene.motion[1]
                    if (
                        np.linalg.norm(fresh - v) < 0.0015
                        and np.linalg.norm(fresh) < 0.008
                    ):
                        self.tracking_log[t] = {
                            "velocity_delta": (0.4 * (fresh - v)).tolist()
                        }
                        v = 0.6 * v + 0.4 * fresh
                arm = s.side + "_arm_joint_state"
                jaw = s.side + "_ee_joint_state"
                start = p.copy()
                start[2] -= TABLE
                prev = q.copy()
                before = p.copy()
                path = []
                if self.feedback is not None:
                    from .physics import tracking_segment

                    tuned = tracking_segment(
                        row, start[2] * 1000, v * 1000, scene.target_height
                    )
                    self.feedback.note("follow", requested=row, tuned=tuned)
                    args = tuned[1:]
                for point, gap in follow_samples(
                    start, v, *args[:2], float(s.cmd[jaw][0]), args[2]
                ):
                    point[2] += TABLE
                    sol = ik(s.side, prev, point, r, local=True)
                    actual, _ = fk(s.side, sol)
                    if not np.isfinite(sol).all():
                        raise ValueError("invalid IK")
                    if not (
                        -0.53 < actual[0] < 0.53
                        and -0.46 < actual[1] < 0.25
                        and TABLE - 0.004 <= actual[2] < 1.15
                    ):
                        raise ValueError("workspace limit")
                    if (
                        np.linalg.norm(actual - before) > 0.010
                        or np.max(abs(sol - prev)) > 0.0611
                    ):
                        raise ValueError("joint rate limit")
                    path.append({**s.cmd, arm: sol.tolist(), jaw: [float(gap)]})
                    prev = sol
                    before = actual
                s.remaining = path
        elif op in ("xy", "pixel", "z"):
            if not s.side:
                raise ValueError("select arm")
            _, p, _ = measured(state, s.side)
            if self.feedback is not None:
                self.feedback.move(
                    s,
                    state,
                    kin,
                    scene,
                    self.history,
                    self.index,
                    row,
                    t,
                    self.ops[self.index + 1 :],
                )
            elif op == "z":
                if abs((p[2] - TABLE) * 1000 - args[0]) > 1.5:
                    s.start(state, "target_z", None, args[0])
            else:
                goal = world(*args) if op == "pixel" else np.array(args) * 0.001
                if self.history is not None:
                    goal = self.history.commit(
                        self.index, goal, self.tracking_log.setdefault(t, {}), t
                    )
                if np.linalg.norm(goal - p[:2]) > 0.002:
                    s.start(state, "move_xy", (0, 0), target=goal)
        else:
            s.start(state, "vertical" if op == "down" else op, None)
        self.start = None
        self.index += 1
        return False
