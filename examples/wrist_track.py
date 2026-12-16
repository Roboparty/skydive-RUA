# SPDX-FileCopyrightText: 2026 RoboParty
# SPDX-License-Identifier: GPL-3.0-only
"""X5 wrist RGB tracking. No simulator object state or evaluator input."""

import cv2
import numpy as np


class WristTrack:
    def __init__(self):
        self.z0 = None
        self.held = False
        self.bad = 0
        self.lost = False

    def features(self, image):
        if image.size != (640, 480):
            raise ValueError("expected X5 640x480 wrist view")
        rgb = cv2.GaussianBlur(np.asarray(image), (5, 5), 1.3)
        return cv2.resize(rgb, (320, 240), interpolation=cv2.INTER_AREA)

    def motion(self, frame):
        # Four patches above the jaws. Require texture and agreement.
        estimates = []
        for x, y in [(160, 48), (140, 83), (180, 83), (160, 116)]:
            template = self.ref[y - 22 : y + 22, x - 26 : x + 26]
            if np.max(template.std(axis=(0, 1))) < 6 or np.mean(template < 15) > 0.10:
                continue
            search = frame[y - 46 : y + 46, x - 54 : x + 54]
            best = (-1, None, None, None)
            for scale in (1.0, 0.80, 0.64, 1.2):
                patch = cv2.resize(template, None, fx=scale, fy=scale)
                scores = cv2.matchTemplate(search, patch, cv2.TM_CCOEFF_NORMED)
                _, score, _, (a, b) = cv2.minMaxLoc(scores)
                if scale != 1:
                    score -= 0.065
                if score > best[0]:
                    best = (
                        score,
                        a + patch.shape[1] / 2 - 54,
                        b + patch.shape[0] / 2 - 46,
                        scale,
                    )
            if best[0] > 0.58:
                estimates.append(best)
        if not estimates:
            return {}
        confidence, dx, dy, scale = np.median(estimates, axis=0)
        shift = 2 * float(np.hypot(dx, dy))
        state = "uncertain"
        if len(estimates) >= 2 or confidence > 0.85:
            if shift < 19 and 0.9 < scale < 1.12:
                state = "stable"
            elif shift > 28 or scale < 0.85 or scale > 1.15:
                state = "relative_motion"
        return {
            "state": state,
            "matches": len(estimates),
            "shift_px": round(shift, 1),
            "dx_px": round(float(dx) * 2, 1),
            "dy_px": round(float(dy) * 2, 1),
            "scale": float(scale),
            "score": round(float(confidence), 3),
        }

    def update(self, image, z, gap, receipt=None):
        """Use one tracker per arm. Only pass successful open/close receipts.

        z is measured fingertip height in mm, gap is normalized joint opening.
        Pixel offsets are relative to the wrist camera at closure.
        """
        if receipt == "open":
            self.z0 = None
        if receipt == "close" and self.z0 is None:
            self.z0 = z
            self.held = self.lost = False
            self.bad = 0
            self.ref = self.features(image)
        if self.z0 is None:
            return {}
        dz = z - self.z0
        data = {"tip_dz": dz, "state": "uncertain", "matches": 0}
        data.update(self.motion(self.features(image)))
        if dz >= 22:
            if data["state"] == "stable" and gap > 0.045 and not self.lost:
                self.held = True
                self.bad = 0
                data.update(state="likely_held", lift_proxy_mm=dz)
            elif gap < 0.025 or (
                data["state"] == "relative_motion"
                and (gap < 0.06 or data["shift_px"] > 36)
            ):
                self.bad += 1
                if self.bad >= 2:
                    self.lost = True
            else:
                self.bad = 0
        if self.lost:
            data["state"] = "possible_slip" if self.held else "likely_empty"
        return data
