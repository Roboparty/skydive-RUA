# SPDX-FileCopyrightText: 2026 RoboParty
# SPDX-License-Identifier: GPL-3.0-only
"""RGB-D tabletop tracking using a calibrated head camera, independent of simulator labels."""

import cv2
import numpy as np


def wrap(a):
    return (a + np.pi) % (2 * np.pi) - np.pi


def unit(a):
    return np.array([np.cos(a), np.sin(a)])


class Scene:
    def __init__(self, K, pose, table, *, auto_reference=True):
        self.auto_reference = auto_reference
        v, u = np.indices((480, 640), dtype=np.float32)
        self.rays = (
            np.stack(
                ((u - K[0, 2]) / K[0, 0], (v - K[1, 2]) / K[1, 1], np.ones_like(u)),
                axis=-1,
            )
            @ pose[:3, :3].T
        ).astype(np.float32)
        self.eye = pose[:3, 3].astype(np.float32)
        self.table = table
        self.ref = None
        self.tracks = {}
        self.next_id = 0
        self.match = None
        self.pad = None
        self.piece = None
        self.fresh = -1
        self.history_tick = None
        self.catalog = {}
        self.selected = None
        self.velocity = None
        self.motion = None
        self.match_tick = -1
        self.target_height = 0.0
        self.surface_mm = 0.0

    def predict(self, tick, horizon, max_age=6):
        """Predict in simulation ticks, refusing to extrapolate stale observations."""
        if (
            self.match is None
            or not 0 <= tick - self.match_tick <= max_age
            or not 0 <= horizon <= 32
        ):
            return None
        return np.array(self.match["xy"]) + np.array(self.match["vel"]) * (
            tick - self.match_tick + horizon
        )

    def components(self, mask, minimum):
        count, lab, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8))
        for k in range(1, count):
            x, y, w, h, n = stats[k]
            if n < minimum or n > 4500 or w > 114 or h > 104:
                continue
            j, i = np.nonzero(lab[y : y + h, x : x + w] == k)
            yield j + y, i + x

    def belt(self, depth, rgb, t):
        """Match the first visible object against later tracks. Use predict for control."""
        if self.history_tick is not None and t <= self.history_tick:
            raise ValueError("observations must advance monotonically")
        self.history_tick = t
        h = self.eye[2] - self.table + self.rays[:, :, 2] * depth
        mask = (h > 0.003) & (h < 0.10)
        mask[:125] = False
        mask[278:] = False
        mask[:, :6] = False
        mask[:, 634:] = False
        used = set()
        for j, i in self.components(mask, 38):
            pts = self.eye + self.rays[j, i] * depth[j, i, None]
            xy = np.median(pts[:, :2], axis=0)
            if abs(xy[0]) > 0.80 or not -0.23 < xy[1] < 0.15:
                continue
            color = rgb[j, i].astype(float)
            desc = np.histogramdd(color, bins=6, range=((0, 256),) * 3)[0].ravel()
            desc = np.sqrt(desc / desc.sum())
            height = float(np.percentile(h[j, i], 88))
            area = float(len(i) * np.median(depth[j, i]) ** 2)
            candidates = []
            for key, tr in self.tracks.items():
                dt = t - tr["t"]
                if key in used or dt <= 0 or dt > 18:
                    continue
                err = np.linalg.norm(tr["xy"] + tr["vel"] * dt - xy)
                if err < 0.020 + 0.005 * dt and tr["desc"] @ desc > 0.38:
                    candidates.append((err + 0.03 * (1 - tr["desc"] @ desc), key))
            if candidates:
                key = min(candidates)[1]
                tr = self.tracks[key]
                dt = t - tr["t"]
                v = (xy - tr["xy"]) / dt
                tr["vel"] = 0.65 * tr["vel"] + 0.35 * v
                tr["count"] += 1
                tr["desc"] = 0.75 * tr["desc"] + 0.25 * desc
                tr["desc"] /= np.linalg.norm(tr["desc"])
            else:
                key = self.next_id
                self.next_id += 1
                tr = {"count": 1, "vel": np.zeros(2), "desc": desc, "first": t}
                self.tracks[key] = tr
            tr.update(xy=xy, t=t, h=height, area=area)
            used.add(key)
        self.tracks = {k: v for k, v in self.tracks.items() if t - v["t"] <= 18}
        for key in used:
            tr = self.tracks[key]
            if key not in self.catalog and len(self.catalog) < 256:
                self.catalog[key] = (
                    key,
                    tr["desc"].copy(),
                    tr["area"],
                    tr["h"],
                    float(tr["xy"][0]),
                )
        if self.selected in used:
            tr = self.tracks[self.selected]
            self.motion = (tr["xy"].copy(), tr["vel"].copy(), t)
        if self.ref is None and used and self.auto_reference:
            key = max(used, key=lambda k: self.tracks[k]["area"])
            tr = self.tracks[key]
            self.ref = (key, tr["desc"].copy(), tr["area"], tr["h"], float(tr["xy"][0]))
        if self.ref is None:
            return
        k0, ref, area, height, _ = self.ref
        proposals = []
        for key in used:
            tr = self.tracks[key]
            if (
                key == k0
                or (tr["first"] <= 8 if self.auto_reference else key <= k0)
                or tr["count"] < 3
            ):
                continue
            score = (
                float(tr["desc"] @ ref)
                - 0.17 * abs(np.log(tr["area"] / area))
                - 4 * abs(tr["h"] - height)
            )
            if self.auto_reference:
                acceptable = (
                    score > 0.51
                    and 0.001 < tr["vel"][0] < 0.009
                    and abs(tr["vel"][1]) < 0.002
                )
            else:
                acceptable = score > 0.66 and 0.001 < np.linalg.norm(tr["vel"]) < 0.009
            if acceptable:
                proposals.append((score, key))
        proposals.sort(reverse=True)
        if proposals and (
            len(proposals) == 1 or proposals[0][0] - proposals[1][0] > 0.085
        ):
            score, key = proposals[0]
            tr = self.tracks[key]
            if (
                self.match is None
                or self.match["id"] == key
                or t - self.match_tick > 20
            ):
                self.match = {
                    "id": key,
                    "xy": tr["xy"].tolist(),
                    "vel": tr["vel"].tolist(),
                    "score": score,
                    "h": tr["h"],
                }
                self.fresh = t
                self.match_tick = t
        return self.match

    def fit_t(self, j, i, z):
        rays = self.rays[j, i]
        pts = self.eye + rays * ((self.table + z - self.eye[2]) / rays[:, 2:3])
        pts = pts[:, :2].astype(float)
        pts = pts[:: max(1, len(pts) // 400)]
        # Search the stem direction and score a T silhouette in metric coordinates.
        q = pts - pts.mean(axis=0)
        angles = np.deg2rad(np.arange(0, 360, 2))
        cs = np.cos(angles)
        sn = np.sin(angles)
        x = q[:, 0, None] * cs + q[:, 1, None] * sn
        y = q[:, 1, None] * cs - q[:, 0, None] * sn
        cx = (np.max(x, axis=0) + np.min(x, axis=0)) * 0.5
        cy = (np.max(y, axis=0) + np.min(y, axis=0)) * 0.5
        x -= cx
        y -= cy
        inside = (abs(x) < 0.041) & (abs(y) < 0.031) & ((x > 0.019) | (abs(y) < 0.011))
        score = inside.mean(axis=0) - 15 * (
            abs(np.ptp(x, axis=0) - 0.078) + abs(np.ptp(y, axis=0) - 0.058)
        )
        k = int(np.argmax(score))
        if score[k] < 0.62:
            return None
        return np.r_[
            pts.mean(axis=0)
            + [cx[k] * cs[k] - cy[k] * sn[k], cx[k] * sn[k] + cy[k] * cs[k]],
            angles[k],
        ]

    def push(self, depth, rgb, t):
        r, g, b = rgb.astype(np.int16).transpose(2, 0, 1)
        h = self.eye[2] - self.table + self.rays[:, :, 2] * depth
        red = (r > 95) & (r > g * 1.55) & (r > b * 1.35) & (h > 0.009) & (h < 0.022)
        grey = (
            (np.maximum.reduce([r, g, b]) - np.minimum.reduce([r, g, b]) < 28)
            & (r > 55)
            & (r < 182)
            & (abs(h) < 0.005)
        )
        for col, mask, z in [("piece", red, 0.015), ("pad", grey, 0.0)]:
            if col == "pad" and self.pad is not None:
                continue
            mask[:170] = False
            mask[355:] = False
            for j, i in sorted(self.components(mask, 120), key=lambda p: -len(p[0])):
                fit = self.fit_t(j, i, z)
                if fit is None:
                    continue
                if col == "piece":
                    self.fresh = t
                    self.piece = fit
                    self.surface_mm = float(np.median(h[j, i]) * 1000)
                else:
                    self.pad = fit
                break
        return self.piece


def push_plan(piece, pad):
    """Return an approach point, push endpoint and push direction in table XY."""
    diff = pad[:2] - piece[:2]
    distance = np.linalg.norm(diff)
    turn = wrap(pad[2] - piece[2])
    if distance < 0.006 and abs(turn) < 0.105:
        return None
    axis = diff / max(0.001, distance)
    if distance < 0.035 and abs(turn) > 0.12:
        axis = np.sign(turn) * unit(piece[2] + np.pi / 2)
    normal = np.array([-axis[1], axis[0]])
    # Offset the line of force to generate a torque towards the target angle.
    offset = -np.clip(turn * 0.015, -0.020, 0.020) * normal
    contact = piece[:2] + offset
    behind = contact - 0.074 * axis
    length = min(0.155, max(0.012, distance - 0.004))
    if distance < 0.035:
        length = 0.018
    return behind, contact + axis * (length - 0.035), axis


def follow_path(start, center, velocity, table_z):
    """Simulated X5 intercept samples (XYZ metres, normalized opening).

    A 25 Hz local executor must validate the complete trajectory against its
    IK, motion limits and workspace before claiming it. This is feedforward
    after the final accepted visual observation.
    """
    start, center, velocity = (
        np.asarray(v, dtype=float) for v in (start, center, velocity)
    )
    if start.shape != (3,) or center.shape != (2,) or velocity.shape != (2,):
        raise ValueError("invalid intercept dimensions")
    if (
        not np.isfinite(np.r_[start, center, velocity, table_z]).all()
        or not 0.0015 < velocity[0] < 0.008
        or abs(velocity[1]) >= 0.002
    ):
        raise ValueError("unreliable track")
    if (
        abs(start[2] - table_z - 0.070) > 0.008
        or np.linalg.norm(start[:2] - center) > 0.05
    ):
        raise ValueError("outside approach window")
    path = []
    for k in range(1, 53):
        descend = min(1.0, k / 15)
        lift = min(1.0, max(0.0, (k - 27) / 25))
        predicted = center + min(30, k + 2) * velocity
        xy = start[:2] + min(1.0, k / 10) * (predicted - start[:2])
        z = table_z + 0.070 - 0.063 * descend + 0.138 * lift
        gap = 1.0 - min(1.0, max(0.0, (k - 13) / 10))
        path.append((np.r_[xy, z], gap))
    return path
