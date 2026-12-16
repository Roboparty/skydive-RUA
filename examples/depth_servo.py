# SPDX-FileCopyrightText: 2026 RoboParty
# SPDX-License-Identifier: GPL-3.0-only
"""Horizontal surface tracking from calibrated optical-axis depth in metres."""

import cv2
import numpy as np


def locate(depth, hint, intrinsics, pose, table, radius=0.038):
    """Find a compact, near-horizontal visible surface around an XY hint.

    pose maps OpenCV camera coordinates to world, intrinsics is a 3x3 K.
    Return None when the view is ambiguous or the object is obscured.
    """
    if depth.ndim != 2 or pose.shape != (4, 4) or intrinsics.shape != (3, 3):
        raise ValueError("expected 2D depth, 4x4 camera pose and 3x3 intrinsics")
    hint = np.asarray(hint, dtype=float)
    if hint.shape != (2,) or not np.isfinite(hint).all():
        return None
    u0, v0 = intrinsics[:2, 2]
    fx, fy = intrinsics[0, 0], intrinsics[1, 1]
    p = pose[:3, :3].T @ (np.r_[hint, table] - pose[:3, 3])
    if p[2] <= 0:
        return None
    u, v = round(u0 + fx * p[0] / p[2]), round(v0 + fy * p[1] / p[2])
    if not (0 <= u < depth.shape[1] and 0 <= v < depth.shape[0]):
        return None
    x, y = max(0, u - 75), max(0, v - 75)
    z = depth[y : v + 76, x : u + 76]
    if min(z.shape) < 3:
        return None
    j, i = np.indices(z.shape, dtype=np.float32)
    xyz = np.stack(((i + x - u0) / fx, (j + y - v0) / fy, np.ones_like(i)), axis=-1)
    xyz = (xyz @ pose[:3, :3].T) * np.where(np.isfinite(z), z, 0)[:, :, None] + pose[
        :3, 3
    ]
    h = xyz[:, :, 2] - table
    dx, dy = xyz[:, :, 0] - hint[0], xyz[:, :, 1] - hint[1]
    ok = (z > 0.05) & (h > 0.008) & (h < 0.145) & (dx * dx + dy * dy < radius**2)
    flat = (
        ok
        & (np.abs(np.gradient(h, axis=0)) < 0.0018)
        & (np.abs(np.gradient(h, axis=1)) < 0.0018)
    )
    candidates = []
    for contour in cv2.findContours(
        flat.astype("uint8"), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
    )[0]:
        if cv2.contourArea(contour) < 18:
            continue
        mask = np.zeros(z.shape, "uint8")
        cv2.drawContours(mask, [contour], -1, 1, -1)
        pts = xyz[flat & (mask > 0)]
        if len(pts) < 30 or np.ptp(pts[:, 2]) > 0.004:
            continue
        rect = cv2.minAreaRect(pts[:, :2].astype(np.float32))
        center = np.array(rect[0])
        spans = np.array(rect[1])
        dist = float(np.linalg.norm(center - hint))
        if min(spans) < 0.009 or max(spans) > 0.085 or dist > 0.017:
            continue
        if np.max(np.linalg.norm(pts[:, :2] - hint, axis=1)) > radius - 0.001:
            continue
        if cv2.contourArea(
            cv2.convexHull(pts[:, :2].astype(np.float32))
        ) < 0.65 * np.prod(spans):
            continue
        candidates.append((dist, center, float(np.median(pts[:, 2])), len(pts)))
    candidates.sort(key=lambda c: c[0])
    if not candidates or (
        len(candidates) > 1 and candidates[1][0] - candidates[0][0] < 0.006
    ):
        return None
    return candidates[0][1:]


class VisualServo:
    """Keep the initial identity and limit lateral corrections per sample."""

    def __init__(self, hint, mode):
        self.hint = np.asarray(hint, dtype=float)
        if mode not in ("snap", "loop"):
            raise ValueError("mode must be snap or loop")
        self.mode = mode
        self.goal = self.hint.copy()
        self.height = None
        self.observed = 0

    def update(self, detection):
        if detection is None:
            return "occluded"
        center, height, _ = detection
        if not np.isfinite(center).all() or not np.isfinite(height):
            return "invalid"
        if np.linalg.norm(center - self.hint) > 0.017:
            return "out_of_range"
        if self.height is not None and (
            abs(height - self.height) > 0.005
            or np.linalg.norm(center - self.goal) > 0.007
        ):
            return "identity_change"
        self.observed += 1
        if self.height is None:
            self.height = height
            self.goal = center.copy()
            return "locked"
        if self.mode == "snap":
            return "fixed"
        delta = center - self.goal
        self.goal += delta * min(0.5, 0.001 / max(1e-9, np.linalg.norm(delta)))
        return "tracked"

    def correction(self, initial_goal, previous_xy, measured_xy):
        """Requested XY offset in metres. Validate IK and limits before applying."""
        if not self.observed or self.mode != "loop":
            return np.zeros(2)
        lag = np.asarray(previous_xy) - measured_xy
        offset = self.goal - initial_goal + np.clip(0.2 * lag, -0.001, 0.001)
        if not np.isfinite(offset).all():
            raise ValueError("invalid motion state")
        return offset * min(1.0, 0.004 / max(1e-9, np.linalg.norm(offset)))
