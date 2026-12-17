# SPDX-License-Identifier: GPL-3.0-only
"""One bounded program in flight, one provisional successor. SI units."""

import numpy as np


def _valid_pose(pos, rot):
    return (
        np.shape(pos) == (3,)
        and np.shape(rot) == (3, 3)
        and np.isfinite(pos).all()
        and np.isfinite(rot).all()
        and np.allclose(rot.T @ rot, np.eye(3), atol=1e-5)
        and np.linalg.det(rot) > 0
    )


class EndpointWindow:
    """Only speculate at the tail of a non-contact transit.

    The executor sends the validated joint path's endpoint. A candidate
    expires normally even while queued. Never predict grasp success.
    """

    def __init__(self):
        self.pending = None
        self.interval = None
        self.seconds = 0.10

    def observe(self, tick, stamp):
        if self.interval is not None:
            i, t = self.interval
            if tick > i and stamp > t:
                dt = (stamp - t) / (tick - i)
                self.seconds = 0.7 * self.seconds + 0.3 * min(0.5, max(0.04, dt))
        self.interval = (tick, stamp)

    def offer(self, policy, action_id, packet, measure, table):
        side = packet["side"]
        if (
            self.pending
            or not side
            or packet["active"] != action_id
            or packet.get("tail") not in ("xy", "pixel", "z", "down", "home")
            or not packet["target"]
            or packet["remaining"] < 2
            or packet["remaining"] * self.seconds > 1.85
        ):
            return
        _, pos, rot = measure(packet["target"], side)
        if not _valid_pose(pos, rot) or not np.isfinite(table) or pos[2] < table + 0.075:
            return
        xyz = np.rint(1000 * (pos - [0, 0, table])).astype(int)
        label = (
            f"{side} {packet['tail']} ends XYZ {xyz.tolist()} mm. Grasp not verified."
        )
        if policy.predict_next(action_id, label):
            self.pending = (action_id, side, pos.copy(), rot.copy())

    def verify(self, action_id, result, packet, measure):
        target, self.pending = self.pending, None
        if not target or result != "completed":
            return False
        token, side, pos, rot = target
        if action_id != token or side != packet["side"]:
            return False
        _, p, r = measure(packet["state"], side)
        if not _valid_pose(p, r):
            return False
        angle = np.arccos(np.clip((np.trace(rot.T @ r) - 1) / 2, -1.0, 1.0))
        return bool(np.linalg.norm(p - pos) <= 0.006 and angle <= np.deg2rad(4))
