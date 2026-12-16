# SPDX-FileCopyrightText: 2026 RoboParty
# SPDX-License-Identifier: GPL-3.0-only
"""Numeric projection for simulated tabletop movements. No goal text or task ID."""

import numpy as np


def norm(x):
    return float(np.linalg.norm(x))


def checked(original, proposed):
    """Discrete choices, direction of gripper intent and object IDs are immutable."""
    if (
        not original
        or not proposed
        or original[0] != proposed[0]
        or len(proposed) != len(original)
    ):
        raise ValueError("changed primitive")
    allowed = {"xy": (1, 2), "z": (1,), "lead": (1,), "follow": (1, 2)}.get(
        original[0], ()
    )
    if any(
        a != b for i, (a, b) in enumerate(zip(original, proposed)) if i not in allowed
    ):
        raise ValueError("changed discrete intent")
    return tuple(proposed)


def height_mm(request, surface_mm):
    """Trade depth of contact against plane clearance and deviation from the request."""
    if (
        not np.isfinite(surface_mm)
        or not 6 <= surface_mm <= 85
        or request > surface_mm + 12
    ):
        return request
    h = np.arange(max(3, request - 12), min(240, request + 12) + 1)
    loss = (
        ((h - 0.38 * surface_mm) / 3) ** 2
        + ((h - request) / 10) ** 2
        + np.maximum(0, 5 - h) ** 2
    )
    return int(h[loss.argmin()])


def tracking_segment(row, z, velocity, surface):
    _, h, n, gap = row
    h2 = height_mm(h, surface)
    # Preserve vertical intent on approach, level travel and ascent.
    if h > z + 2:
        h2 = h
    elif abs(h - z) < 3:
        h2 = round(z)
    elif h <= z - 3:
        h2 = min(round(z), h2)
    h2 = int(np.clip(h2, 3, 240))
    ticks = np.arange(4, 41)
    vertical = abs(h2 - z) / ticks
    speed = np.hypot(vertical, norm(velocity))
    preferred = 5.2 if h2 > z else 4.2
    loss = ((ticks - n) / 7) ** 2
    if abs(h2 - z) > 3:
        loss += ((vertical - preferred) / 0.85) ** 2
    if gap == 0:
        loss += np.maximum(0, 10 - ticks) ** 2
    loss[speed > 8.7] = np.inf
    if not np.isfinite(loss).any():
        raise ValueError("no feasible duration")
    return ("follow", h2, int(ticks[np.argmin(loss)]), gap)


def crossings(request, tip, xy, v, side, horizon):
    """Rank intercept coordinates in mm using approach time and future reach."""
    if abs(v[0]) < 1:
        return []
    sign = 1 if side == "right" else -1
    options = []
    for x in sorted(set(range(-475, 476, 5)) | {request}):
        t = (x - xy[0]) / v[0]
        if not 0 < t <= 260:
            continue
        target = xy + t * v
        end = target + horizon * v
        travel = norm(target - tip[:2])
        if travel > 315 or not -450 < target[1] < 240 or abs(end[0]) > 510:
            continue
        margin = t - travel / 5.5 - abs(tip[2] - 65) / 5.5 - 14
        if margin < 0:
            continue
        # Shoulder-centred motion with allowance for the rest of the batch.
        center = (target[0] + end[0]) / 2
        loss = (
            ((x - request) / 155) ** 2
            + ((center - 300 * sign) / 66) ** 2
            + (travel / 300) ** 2
            + max(0, 18 - margin) ** 2
        )
        options.append((loss, x))
    return [int(x) for _, x in sorted(options)]


def planar_candidates(request, tip, pose, goal):
    """Local quasi-static line-of-action fit, all distances in mm."""
    request = np.asarray(request, dtype=float)
    raw = request - tip[:2]
    d = norm(raw)
    if d < 1:
        return [request]
    options = []
    if pose is not None and goal is not None:
        center = pose[:2]
        diff = goal[:2] - center
        dist = norm(diff)
        if dist > 3:
            axis = diff / dist
            lateral = np.array([-axis[1], axis[0]])
            angle = (goal[2] - pose[2] + np.pi) % (2 * np.pi) - np.pi
            offset = -np.clip(angle * 14, -21, 21)
            # A raised endpoint near a surface can be biased toward its trailing edge.
            if (
                tip[2] > 40
                and norm(request - center) < 130
                and (request - center) @ axis < 15
            ):
                for gap in (60, 76, 90):
                    for bias in (offset, offset / 2, 0):
                        end = center - axis * gap + lateral * bias
                        loss = (
                            (norm(end - request) / 55) ** 2
                            + ((gap - 74) / 16) ** 2
                            + ((bias - offset) / 12) ** 2
                        )
                        options.append((loss, end))
            elif tip[2] <= 40 and norm(tip[:2] - center) < 155 and raw @ axis > 0:
                # Compare predicted translation and torque against desired relative pose.
                for length in np.linspace(0.55 * d, min(315, 1.18 * d), 9):
                    for a in np.linspace(-0.85, 0.85, 29):
                        u = np.cos(a) * axis + np.sin(a) * lateral
                        r = center - tip[:2]
                        n = np.array([-u[1], u[0]])
                        lever = float(r @ n)
                        if abs(lever) > 43 or r @ u < 0:
                            continue
                        advance = max(0, length - max(0, r @ u - 36))
                        turn = advance * lever / 2300
                        end = tip[:2] + length * u
                        loss = (
                            (norm(diff - advance * u) / 70) ** 2
                            + ((turn - angle) / 0.85) ** 2
                            + (norm(end - request) / 115) ** 2
                        )
                        loss += (max(0, abs(lever) - 23) / 8) ** 2
                        options.append((loss, end))
    ranked = [
        q for _, q in sorted(options, key=lambda v: v[0]) if norm(q - request) <= 110
    ]
    ranked.extend(tip[:2] + raw * f for f in [1.0, 0.92, 0.8, 0.65, 0.5, 0.35])
    return [
        q
        for q in ranked
        if norm(q - tip[:2]) <= 319
        and abs(q[0]) < 529
        and -459 < q[1] < 249
        and (q - tip[:2]) @ raw > 0
    ]


def tune(
    row,
    tail,
    tip,
    side,
    opening,
    surface=0,
    motion=None,
    pose=None,
    goal=None,
    feasible=None,
):
    """Return one numeric revision. The caller still validates the full path."""
    op = row[0]
    if not np.isfinite(tip).all() or not np.isfinite(opening):
        raise ValueError("invalid tool state")
    for data in (motion, pose, goal):
        if data is not None and not np.isfinite(data).all():
            raise ValueError("nonfinite scene")
    if not np.isfinite(surface):
        raise ValueError("invalid surface height")
    result = row
    if op == "follow" and motion is not None:
        result = tracking_segment(row, tip[2], motion[1], surface)
    elif op == "z" and row[1] < tip[2] - 3:
        # For a spread jaw the finger pads can make contact while the
        # modeled central tip is still above the support. Do not lower the
        # requested height below the clearance of the projected fingers.
        target = height_mm(row[1], surface)
        if surface and row[1] <= surface + 12:
            floor = round(5 + 6 * np.clip(opening, 0, 1))
            target = min(round(tip[2]), max(floor, target))
        result = (op, int(target))
    elif op == "lead" and motion is not None:
        horizon = min(60, sum(x[2] for x in tail if x[0] == "follow"))
        for x in crossings(row[1], tip, *motion, side, horizon)[:12]:
            xy, v = motion
            end = xy + v * ((x - xy[0]) / v[0])
            if feasible is None or (feasible(end) and feasible(end + v * horizon)):
                result = (op, x)
                break
    elif op == "xy":
        candidates = planar_candidates(row[1:], tip, pose, goal)
        # Include contracted fallback candidates even if a dense contact
        # search dominates the top ranks.
        for point in candidates[:10] + candidates[-6:]:
            rounded = np.rint(point).astype(int)
            if feasible is None or feasible(rounded):
                result = (op, int(rounded[0]), int(rounded[1]))
                break
    return checked(row, result)


def optimize(row, tail, s, scene, state, t, kin):
    if not s.side or row[0] not in ("xy", "z", "follow", "lead"):
        return row
    q, p, r = kin.measured(state, s.side)
    TABLE = kin.TABLE
    tip = (p - [0, 0, TABLE]) * 1000
    gap = float(s.cmd[s.side + "_ee_joint_state"][0])
    motion = None
    surface = 0.0
    piece = None
    goal = None
    if scene.motion is not None:
        xy, v, last = scene.motion
        latched = scene.velocity is not None and 0 <= t - scene.velocity[1] <= 60
        if row[0] == "follow" and latched:
            v = scene.velocity[0]
        if 0 <= t - last <= 8 or (row[0] == "follow" and latched):
            motion = (np.asarray(xy + v * (t - last)) * 1000, np.asarray(v) * 1000)
            surface = scene.target_height
    if scene.piece is not None and scene.pad is not None and 0 <= t - scene.fresh <= 6:
        piece = scene.piece * np.array([1000.0, 1000.0, 1.0])
        goal = scene.pad * np.array([1000.0, 1000.0, 1.0])
        if np.linalg.norm(piece[:2] - tip[:2]) < 140:
            surface = scene.surface_mm

    def reachable(end):
        try:
            kin.ik(s.side, q, np.r_[end * 0.001, p[2]], r, local=True)
            return True
        except ValueError:
            return False

    out = tune(row, tail, tip, s.side, gap, surface, motion, piece, goal, reachable)
    return out
