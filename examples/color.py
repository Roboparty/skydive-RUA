# SPDX-FileCopyrightText: 2026 RoboParty
# SPDX-License-Identifier: GPL-3.0-only

"""Offline baseline for the fixed two-camera pad console."""

import re
import time

import numpy as np

from rua import Backend, Click


def locate(panel, color):
    # Only the square overhead view is actionable in this profile.
    rgb = np.asarray(panel.crop((43, 84, 601, 642)), dtype=np.float32)
    r, g, b = rgb.transpose(2, 0, 1)
    masks = {
        "RED": (r > 120) & (r > 2 * g) & (r > 2 * b),
        "BLUE": (b > 140) & (b > 1.45 * g) & (b > 2 * r),
        "GREEN": (g > 110) & (g > 2 * r) & (g > 1.3 * b),
        "YELLOW": (r > 150) & (g > 100) & (g > 2 * b) & (r > 0.85 * g),
    }
    y, x = np.nonzero(masks[color])
    if x.size < 300:
        raise ValueError(f"Cannot locate {color} in the overhead view")
    return round(float(x.mean())) + 43, round(float(y.mean())) + 84


class ColorBackend(Backend):
    """Map the demo's constrained task text, RGB panel and receipts to clicks."""

    def connect(self, task, epoch, log):
        super().connect(task, epoch, log)
        goal = task.splitlines()[0]
        for line in task.splitlines():
            if line.startswith("LATEST CORRECTION: Replace"):
                goal = line
        self.order = re.findall(r"\b(?:RED|BLUE|YELLOW|GREEN)\b", goal)
        if not self.order:
            raise ValueError("Expected a pad color in the goal")
        self.index = 0
        self.lifting = False

    def ask(self, ticket, text, im):
        receipt = text.partition("Latest receipt: ")[2].partition(". Check")[0]
        if self.lifting and receipt.startswith("up: completed"):
            self.index += 1
            self.lifting = False
        if self.index == len(self.order):
            x, y = 1100, 450  # Finish
        elif receipt.startswith("point: completed"):
            x, y = 1100, 90  # Lower
        elif receipt.startswith("down:"):
            self.lifting = receipt.startswith("down: completed")
            x, y = 1100, 150  # Raise
        else:
            x, y = locate(im, self.order[self.index])
        self.post(Click(self.epoch, time.monotonic(), x, y, ticket))
