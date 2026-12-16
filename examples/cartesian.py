# SPDX-FileCopyrightText: 2026 RoboParty
# SPDX-License-Identifier: GPL-3.0-only
"""Bounded straight Cartesian path for a simulated X5. Positions in metres."""

import math

import numpy as np


def plan_xyz(start, goal, joints, solve, forward, inside):
    """Return only a fully checked path. solve must preserve the tool rotation.

    The caller owns joint limits, scene checks, cancellation and tracking checks.
    Call solve(previous_joints, xyz) and forward(joints) for each new pose.
    """
    start, goal = np.asarray(start), np.asarray(goal)
    dist = np.linalg.norm(goal - start)
    if not np.isfinite(dist) or dist > 0.32 or dist < 0.001 or not inside(goal):
        raise ValueError("invalid Cartesian target")
    knots = max(1, math.ceil(dist / 0.035))
    qs = [joints]
    for t in np.linspace(0, 1, knots + 1)[1:]:
        qs.append(solve(qs[-1], start + t * (goal - start)))
    qs = np.asarray(qs)
    if not np.isfinite(qs).all():
        raise ValueError("invalid IK solution")
    # Max derivative of cubic smoothstep is 1.5.
    joint_steps = knots * np.max(np.abs(np.diff(qs, axis=0))) / 0.061
    n = max(4, math.ceil(1.5 * max(dist / 0.009, joint_steps)))
    if n > 110:
        raise ValueError("path exceeds tracking budget")
    path = []
    for t in np.linspace(0, 1, n + 1)[1:]:
        v = t * t * (3 - 2 * t) * knots
        k = min(int(v), knots - 1)
        q = qs[k] + (v - k) * (qs[k + 1] - qs[k])
        actual = forward(q)
        error = np.linalg.norm(actual - (start + (v / knots) * (goal - start)))
        if not inside(actual) or not np.isfinite(error) or error > 0.006:
            raise ValueError("path deviation or workspace limit")
        path.append(q)
    return path
