# SPDX-License-Identifier: GPL-3.0-only
"""Observation-only feedback for the simulated Cartesian primitive executor."""

from collections import deque
from copy import copy, deepcopy

import numpy as np

from .physics import crossings, planar_candidates


def velocity(samples):
    """Median of multi-tick displacements, in metres per simulation tick."""
    if len(samples) < 4:
        return None
    t, end = samples[-1]
    slopes = [(end - xy) / (t - k) for k, xy in samples if 3 <= t - k <= 12]
    if len(slopes) < 2:
        return None
    v = np.median(slopes, axis=0)
    if not np.isfinite(v).all() or not 0.001 < np.linalg.norm(v) < 0.008:
        return None
    if np.median(np.linalg.norm(slopes - v, axis=1)) > 0.001:
        return None
    return v


def preview(servo, state, kin, xy, z=None):
    """Plan on a private servo copy. A rejected suffix cannot leak setpoints."""
    if servo.remaining or not np.isfinite(xy).all():
        raise ValueError("busy servo or invalid target")
    trial = copy(servo)
    trial.cmd = deepcopy(servo.cmd)
    trial.remaining = []
    side = servo.side
    path = []
    if z is not None:
        trial.start(state, "target_z", None, z)
        if not trial.remaining:
            raise ValueError("missing height trajectory")
        path.extend(trial.remaining)
        trial.cmd = dict(path[-1])
        state = {**state, **trial.cmd}
        trial.remaining = []
    _, start, _ = kin.measured(state, side)
    if np.linalg.norm(start[:2] - xy) > 0.002:
        trial.start(state, "move_xy", (0, 0), target=xy)
        path.extend(trial.remaining)
    q, pos, _ = kin.measured(servo.cmd, side)
    if not np.isfinite(q).all() or not np.isfinite(pos).all():
        raise ValueError("invalid current pose")
    for cmd in path:
        nq, nxt, _ = kin.measured(cmd, side)
        if (
            not (
                -0.53 < nxt[0] < 0.53
                and -0.46 < nxt[1] < 0.25
                and kin.TABLE - 0.004 <= nxt[2] < 1.15
            )
            or not np.isfinite(nq).all()
            or not np.isfinite(nxt).all()
            or np.max(abs(nq - q)) > 0.0611
            or np.linalg.norm(nxt - pos) > 0.010
        ):
            raise ValueError("path failed rate check")
        q, pos = nq, nxt
    if np.linalg.norm(pos[:2] - xy) > 0.004:
        raise ValueError("path misses target")
    return path


class Feedback:
    """One instance per episode. No access to task labels, poses or rewards."""

    def __init__(self):
        self.tracks = {}
        self.gaps = {}
        self.support = {}
        self.held = {}
        self.events = deque(maxlen=256)
        self.wrists = {}
        self.jaw_event = {}
        self.ready = {}
        self.last_tick = -1
        self.frame = -1
        self.region = None

    def note(self, kind, **fields):
        self.events.append(dict(tick=self.last_tick, kind=kind, **fields))

    def drain(self):
        events = list(self.events)
        self.events.clear()
        return events

    def observe(self, scene, tick, depth=None):
        if tick <= self.last_tick:
            raise ValueError("non-monotone feedback tick")
        self.last_tick = tick
        self.tracks = {k: v for k, v in self.tracks.items() if tick - v[-1][0] <= 8}
        for key, tr in scene.tracks.items():
            if tr["t"] != tick:
                continue
            pts = self.tracks.setdefault(key, deque(maxlen=13))
            pts.append((tick, np.array(tr["xy"], dtype=float)))
        key = scene.selected
        if key in self.tracks and self.tracks[key][-1][0] == tick:
            v = velocity(self.tracks[key])
            if v is not None:
                scene.motion = (self.tracks[key][-1][1].copy(), v, tick)
        if depth is not None:
            self.frame = tick
            self.region = scene.eye + scene.rays * depth[..., None]

    def surface(self, uv, table):
        """Local support from current optical-axis depth. Reject large corrections."""
        if self.region is None or self.frame != self.last_tick:
            return None
        u, v = uv
        tile = self.region[max(0, v - 11) : v + 12, max(0, u - 11) : u + 12]
        z = tile[:, :, 2] - table
        points = tile[(z > 0.002) & (z < 0.09) & np.isfinite(tile).all(axis=2)]
        if len(points) < 12:
            return None
        return np.median(points, axis=0)

    def contact(self, side, op, height, gap, visual="uncertain"):
        """Use measured opening after closure and persistence during lift."""
        if not np.isfinite([height, gap]).all():
            raise ValueError("invalid contact observation")
        if op == "open":
            self.support.pop(side, None)
            self.gaps.pop(side, None)
            self.held.pop(side, None)
            return "open"
        if op == "close":
            self.gaps[side] = (height, gap)
            self.ready.pop(side, None)
            self.held[side] = "possible contact" if gap > 0.035 else "closure uncertain"
        if side not in self.gaps:
            return "unknown"
        h0, g0 = self.gaps[side]
        dz = height - h0
        if dz >= 0.022 and self.held[side] not in ("empty", "slip"):
            # Wrist motion includes moving background. A stable residual opening
            # contradicts an empty grasp, so require independent jaw evidence.
            visual_loss = visual in ("possible_slip", "likely_empty")
            collapsed = gap < 0.018 or (gap < 0.5 * g0 and g0 - gap > 0.025)
            if collapsed and (gap < 0.018 or visual_loss):
                self.held[side] = "slip" if g0 > 0.05 else "empty"
            elif visual_loss:
                self.held[side] = "check grip"
            elif gap > 0.035 and visual == "likely_held":
                self.held[side] = "likely held"
        state = self.held[side]
        self.note(
            "contact",
            side=side,
            state=state,
            gap=round(float(gap), 3),
            dz_mm=round(dz * 1000),
        )
        return state

    def completed(self, servo, state, kin, row):
        """Observe a finished primitive before another setpoint is issued."""
        side = servo.side
        if not side:
            return
        _, pos, _ = kin.measured(state, side)
        h = pos[2] - kin.TABLE
        gap = float(state[side + "_ee_joint_state"][0])
        op = row[0]
        if op == "follow" and row[-1] in (0, 1):
            op = "open" if row[-1] else "close"
        if op in ("open", "close"):
            self.jaw_event[side] = op
        status = self.contact(side, op, h, gap, self.ready.get(side, "uncertain"))
        if status in ("empty", "slip") and op in ("z", "follow") and h > 0.045:
            raise ValueError("grip " + status + " after lift")

    def wrist(self, side, image, state, kin):
        from .wrist_track import WristTrack

        if side not in self.wrists:
            self.wrists[side] = WristTrack()
        _, pos, _ = kin.measured(state, side)
        gap = float(state[side + "_ee_joint_state"][0])
        event = self.jaw_event.pop(side, None)
        data = self.wrists[side].update(image, 1000 * (pos[2] - kin.TABLE), gap, event)
        self.ready[side] = data.get("state", "uncertain")
        if data:
            self.note("wrist", side=side, estimate=data)

    def status(self, side, scene):
        parts = []
        if side in self.held:
            parts.append("grip=" + self.held[side])
        if scene.motion is not None:
            xy, v, last = scene.motion
            if 0 <= self.last_tick - last <= 5:
                x, y, vx, vy = np.r_[xy, v] * 1000
                parts.append(f"track={x:.0f},{y:.0f} v={vx:.1f},{vy:.1f}")
        return " ".join(parts)

    def failed(self, reason):
        msg = str(reason).lower()
        if "grip" in msg or "slip" in msg:
            hint = "Open, lift clear, recenter from a new view and retry grasp."
        elif "match" in msg or "cross" in msg or "velocity" in msg:
            hint = "Reacquire matching track. Recompute lead before chasing."
        elif "ik" in msg or "reach" in msg or "rate" in msg:
            hint = "Use a nearer waypoint at safe height or switch available arm."
        else:
            hint = "Reinspect current view. Change the failed action."
        self.note("replan", reason=str(reason)[:90], hint=hint)
        return hint

    def intercept(self, servo, state, kin, scene, tick, requested, tail):
        if scene.motion is None or scene.selected is None:
            raise ValueError("missing matched track")
        pos, v, last = scene.motion
        if (
            not 0 <= tick - last <= 5
            or not np.isfinite(pos).all()
            or not np.isfinite(v).all()
            or not 0.001 <= abs(v[0]) < 0.008
            or np.linalg.norm(v) > 0.008
        ):
            raise ValueError("stale crossing velocity")
        pos = pos + v * (tick - last)
        _, p, r = kin.measured(state, servo.side)
        tip = (p - [0, 0, kin.TABLE]) * 1000
        horizon = max(30, min(60, sum(a[2] for a in tail if a[0] == "follow")))
        choices = crossings(requested, tip, pos * 1000, v * 1000, servo.side, horizon)
        for x in choices[:: max(1, len(choices) // 12)][:12]:
            dt = (x * 0.001 - pos[0]) / v[0]
            point = pos + v * dt
            try:
                path = preview(servo, state, kin, point)
                if len(path) + 5 >= dt:
                    continue
                q, _, _ = kin.measured(path[-1] if path else state, servo.side)
                kin.ik(
                    servo.side,
                    q,
                    np.r_[point + v * horizon, kin.TABLE + 0.08],
                    r,
                    local=True,
                )
            except ValueError:
                continue
            self.note(
                "intercept",
                request=requested,
                x=x,
                eta=round(float(dt)),
                travel=len(path),
                velocity=v.tolist(),
            )
            servo.remaining = path
            return
        raise ValueError("no reachable crossing before deadline")

    def remember_support(self, side, goal, history, tick):
        """Cache a nearby support before it disappears under the carried object."""
        self.support.pop(side, None)
        if history is None or side not in self.gaps or history.tick != tick:
            return
        candidates = [
            (pos, height)
            for pos, height, _ in history.objects.values()
            if 0.008 <= height <= 0.095 and np.linalg.norm(goal - pos) < 0.022
        ]
        if len(candidates) == 1:
            pos, height = candidates[0]
            self.support[side] = (tick, pos.copy(), float(height))

    def release_height(self, side, pos, tick, requested):
        if side not in self.support or side not in self.gaps:
            return requested
        observed, xy, surface = self.support[side]
        grip_z, gap = self.gaps[side]
        if (
            not 0 <= tick - observed <= 120
            or np.linalg.norm(pos[:2] - xy) > 0.022
            or not 0.003 <= grip_z <= 0.06
            or gap < 0.035
        ):
            return requested
        # Keep the same grasp depth above the support plus release clearance.
        target = round((surface + grip_z + 0.005) * 1000)
        if requested < target <= min(240, requested + 25):
            self.note("release_clearance", original=requested, revised=target)
            return target
        return requested

    def move(self, servo, state, kin, scene, history, index, row, tick, tail=()):
        side = servo.side
        _, p, _ = kin.measured(state, side)
        h = p[2] - kin.TABLE
        op, *args = row
        if op == "z":
            requested = args[0]
            if tail and tail[0][0] == "open" and requested < h * 1000:
                requested = min(
                    round(h * 1000), self.release_height(side, p, tick, requested)
                )
            choices = [requested]
            if requested > 100 and h < 0.1 and side not in self.gaps:
                choices += [z for z in (120, 105, 95) if z < requested]
            for z in choices:
                try:
                    if abs(h * 1000 - z) > 1.5:
                        servo.start(state, "target_z", None, z)
                    if z != requested:
                        self.note("height_replan", requested=requested, actual=z)
                    return
                except ValueError:
                    if servo.remaining:
                        raise
            raise ValueError("height outside IK reach")
        raw = kin.world(*args) if op == "pixel" else np.array(args) * 0.001
        if not np.isfinite(raw).all() or np.linalg.norm(raw - p[:2]) > 0.32:
            raise ValueError("outside reach of a single move")
        log = {}
        # A failed identity check requires a new observation and segment.
        goal = history.commit(index, raw, log, tick) if history else raw
        if history:
            self.note("target", **log)
        if (
            op == "pixel"
            and "bind" not in log
            and scene.selected is None
            and h > 0.07
            and side not in self.gaps
        ):
            point = self.surface(args, kin.TABLE)
            if (
                point is not None
                and 0.002 < point[2] - kin.TABLE < 0.018
                and np.linalg.norm(point[:2] - raw) < 0.025
            ):
                # Low-profile targets can merge with a nearby component.
                goal = point[:2]
                if history:
                    history.active = None
                self.note("thin_surface", xy=goal.tolist())
        goals = [goal]
        if (
            op == "xy"
            and scene.piece is not None
            and scene.pad is not None
            and 0 <= tick - scene.fresh <= 5
            and h < 0.035
        ):
            scale = np.array([1000, 1000, 1])
            candidates = planar_candidates(
                goal * 1000,
                (p - [0, 0, kin.TABLE]) * 1000,
                scene.piece * scale,
                scene.pad * scale,
            )
            if candidates and np.linalg.norm(candidates[0] * 0.001 - goal) < 0.05:
                goals.insert(0, candidates[0] * 0.001)
        heights = [None]
        if (
            h > 0.115
            and side not in self.gaps
            and servo.cmd[side + "_ee_joint_state"][0] > 0.8
        ):
            heights.extend(z for z in [115, 95] if z < h * 1000 - 3)
        for candidate in goals:
            for z in heights:
                try:
                    path = preview(servo, state, kin, candidate, z)
                except ValueError:
                    continue
                self.remember_support(side, candidate, history, tick)
                servo.remaining = path
                if z or np.linalg.norm(candidate - goal) > 0.001:
                    self.note("path_replan", height=z, xy=candidate.tolist())
                return
        raise ValueError("no feasible path to target; outside IK reach")
