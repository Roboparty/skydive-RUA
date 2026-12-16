# SPDX-FileCopyrightText: 2026 RoboParty
# SPDX-License-Identifier: GPL-3.0-only

"""Policy contracts. Coordinates are pixel centres in the source camera."""

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np
from PIL import Image


@dataclass(frozen=True)
class Control:
    name: str
    label: str

    # Arguments and units belong to the environment. The model cannot invent them.
    def __post_init__(self):
        if not re.fullmatch(r"[a-z][a-z_0-9]{0,31}", self.name) or self.name in {
            "point",
            "cancel",
            "done",
        }:
            raise ValueError("invalid or reserved control")
        if not 1 <= len(self.label) <= 22:
            raise ValueError("control label length")


@dataclass(frozen=True)
class Profile:
    cameras: tuple[str, ...]
    controls: tuple[Control, ...]
    help: str
    clickable: tuple[str, ...] = ()
    max_age: float = 1.8
    action_timeout: float = 5.0
    inference_timeout: float = 6.0
    max_actions: int = 80
    max_reconnects: int = 2
    patch_threshold: float | None = None
    direct: bool = False
    z_steps_mm: tuple[int, ...] = ()
    target_z_mm: tuple[int, ...] = ()
    idle_seconds: float | None = None

    def __post_init__(self):
        if (
            type(self.direct) is not bool
            or len(self.z_steps_mm) > 16
            or any(
                type(v) is not int or not v or abs(v) > 1000 for v in self.z_steps_mm
            )
        ):
            raise ValueError("invalid direct settings")
        if self.idle_seconds is not None and (
            type(self.idle_seconds) not in (int, float)
            or not 0 < self.idle_seconds <= 60
            or not self.direct
        ):
            raise ValueError("invalid idle interval")
        if self.target_z_mm and (
            not self.direct
            or len(self.target_z_mm) != 2
            or any(type(v) is not int for v in self.target_z_mm)
            or not -1000 <= self.target_z_mm[0] < self.target_z_mm[1] <= 1000
        ):
            raise ValueError("invalid target height bounds")
        if self.z_steps_mm and not self.direct:
            raise ValueError("direct mode required")
        if self.direct and (
            len(self.clickable) > 1
            or any(c.name in ("move_xy", "move_z", "target_z") for c in self.controls)
        ):
            raise ValueError(
                "direct mode accepts one target camera and reserves move_xy, move_z and target_z"
            )
        if self.patch_threshold is not None and not 0 < self.patch_threshold <= 1:
            raise ValueError("invalid patch limit")
        if type(self.max_actions) is not int or type(self.max_reconnects) is not int:
            raise ValueError("invalid budget")
        if not self.help or len(self.help) > 3000:
            raise ValueError("profile description")
        if not 1 <= len(self.cameras) <= 3 or len(set(self.cameras)) != len(
            self.cameras
        ):
            raise ValueError("1-3 unique cameras")
        if any(
            not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_-]{0,17}", c) for c in self.cameras
        ):
            raise ValueError("bad camera id")
        if not set(self.clickable) <= set(self.cameras):
            raise ValueError("clickable cameras missing")
        if not 0 <= len(self.controls) <= 8 or len(
            {c.name for c in self.controls}
        ) != len(self.controls):
            raise ValueError("at most eight distinct controls")
        if (
            not self.clickable
            and not self.controls
            and not self.z_steps_mm
            and not self.target_z_mm
        ):
            raise ValueError("no actions")
        if (
            not 0 < self.max_age <= 60
            or not 0 < self.action_timeout <= 120
            or not 0 < self.inference_timeout <= 120
            or self.max_actions <= 0
            or self.max_reconnects < 0
        ):
            raise ValueError("invalid limits")


@dataclass(frozen=True)
class Observation:
    seq: int
    captured: float
    images: Mapping[str, Image.Image]
    status: str = ""


@dataclass(frozen=True)
class Action:
    id: str
    epoch: int
    frame: int
    name: str
    camera: str | None
    xy: tuple[int, int] | None
    created: float
    expires: float
    mm: int | None = None

    # Simulator ticks and wall time are intentionally separate.
    def wire(self, now):
        return {
            "id": self.id,
            "epoch": self.epoch,
            "frame": self.frame,
            "name": self.name,
            "camera": self.camera,
            "xy": self.xy,
            **({"mm": self.mm} if self.mm is not None else {}),
            "valid_for_ms": max(0, int(1000 * (self.expires - now))),
        }


@dataclass(frozen=True)
class Plane:
    """Adapter for calibrated planar workspaces only; no object coordinates."""

    H: tuple
    limits: tuple

    def project(self, xy):
        p = np.asarray(self.H, dtype=float) @ np.array([*xy, 1.0])
        if not np.isfinite(p).all() or abs(p[2]) < 1e-8:
            raise ValueError("invalid ray")
        x, y = map(float, p[:2] / p[2])
        lo, hi, bot, top = self.limits
        if not (lo <= x <= hi and bot <= y <= top):
            raise ValueError("outside reach")
        return x, y

    def step(self, xy, current, max_step):
        if not math.isfinite(max_step) or max_step <= 0:
            raise ValueError("bad step size")
        x, y = self.project(xy)
        a, b = current
        if not all(math.isfinite(z) for z in (a, b)):
            raise ValueError("bad pose")
        s = min(1.0, max_step / max(1e-12, math.hypot(x - a, y - b)))
        return a + s * (x - a), b + s * (y - b)
