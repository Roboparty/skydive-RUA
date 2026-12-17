# SPDX-License-Identifier: GPL-3.0-only
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np

from examples.primitives import Program
from examples.stream_control import EndpointWindow
from examples.tracking import TargetHistory


class Kin:
    TABLE = 0

    @staticmethod
    def measured(state, side):
        q = np.asarray(state[side + "_arm_joint_state"])
        return q, q, np.eye(3)

    @staticmethod
    def world(u, v):
        return np.array([0.1, 0.0])

    @staticmethod
    def fk(side, q):
        return q, np.eye(3)

    @staticmethod
    def ik(side, q, goal, r, local):
        return goal


def cmd(x, z=0.12):
    return {"left_arm_joint_state": [x, 0.0, z]}


def view(i, x=0.095):
    return SimpleNamespace(
        tracks={
            4: {
                "t": i,
                "xy": np.array([x, 0.0]),
                "desc": np.array([1.0, 0.0]),
                "h": 0.05,
            }
        }
    )


class Tracking(unittest.TestCase):
    def setUp(self):
        self.h = TargetHistory()
        self.h.observe(view(0), 0)
        self.s = SimpleNamespace(side="left", cmd=cmd(0.0), remaining=[], start=Mock())

    def program(self):
        return self.h.program([["pixel", 100, 80]], 0, Kin, [0, 0, 1])

    def test_late_binding(self):
        p = self.program()
        self.h.observe(view(1, 0.105), 1)
        p.step(self.s, None, self.s.cmd, 1, Kin)
        self.assertEqual(p.tail, "pixel")
        np.testing.assert_allclose(self.s.start.call_args.kwargs["target"], [0.105, 0])
        self.assertEqual(p.ops, (("pixel", 100, 80),))

    def test_guard(self):
        with self.assertRaises(ValueError):
            self.h.program([["xy", 99, 0]], 2, Kin, [0, 0, 1])
        with self.assertRaises(ValueError):
            Program([["xy", 99, 0]], history=self.h, optimize_parameters=True)
        for i, scene in enumerate(
            [view(1, 0.14), SimpleNamespace(tracks={}), view(3)], 1
        ):
            if i == 3:
                scene.tracks[4]["desc"] = np.array([0.0, 1.0])
            p = self.program()
            self.h.observe(scene, i)
            with self.assertRaises(ValueError):
                p.step(self.s, None, self.s.cmd, i, Kin)
        self.s.start.assert_not_called()

    def test_missing_current_frame(self):
        with self.assertRaises(ValueError):
            self.program().step(self.s, None, self.s.cmd, 2, Kin)

    def test_no_track_preserves_raw_goal(self):
        p = self.h.program([["xy", 195, 0]], 0, Kin, [0, 0, 1])
        p.step(self.s, None, self.s.cmd, 0, Kin)
        np.testing.assert_allclose(self.s.start.call_args.kwargs["target"], [0.195, 0])

    def test_airborne_suffix(self):
        p = self.program()
        p.step(self.s, None, self.s.cmd, 0, Kin)
        path = [cmd(x) for x in np.linspace(0.005, 0.095, 19)]
        self.s.remaining = path
        self.h.observe(view(3, 0.108), 3)
        p.step(self.s, None, self.s.cmd, 3, Kin)
        self.assertEqual(len(self.s.remaining), 19)
        self.assertAlmostEqual(self.s.remaining[-1]["left_arm_joint_state"][0], 0.099)
        self.assertEqual(path[-1], cmd(0.095))
        self.assertIn("refine", p.tracking_log[3])
        self.assertEqual(self.s.cmd, cmd(0.0))

    def test_bad_path_never_partially_applied(self):
        p = self.program()
        p.step(self.s, None, self.s.cmd, 0, Kin)
        path = [cmd(x) for x in np.linspace(0.005, 0.095, 19)]
        path[10] = cmd(0.29)
        self.s.remaining = path
        self.h.observe(view(3, 0.108), 3)
        p.step(self.s, None, self.s.cmd, 3, Kin)
        self.assertIs(self.s.remaining, path)
        self.assertEqual(p.tracking_log[3]["skipped"], "trajectory")


class Endpoint(unittest.TestCase):
    def test_single_use_and_rejection(self):
        w = EndpointWindow()
        policy = Mock()
        pkt = {
            "active": "a",
            "side": "left",
            "tail": "close",
            "target": cmd(0.1),
            "state": cmd(0.1),
            "remaining": 10,
        }
        w.offer(policy, "a", pkt, Kin.measured, 0)
        policy.predict_next.assert_not_called()
        pkt["tail"] = "z"
        for _ in range(2):
            w.offer(policy, "a", pkt, Kin.measured, 0)
        policy.predict_next.assert_called_once()
        self.assertTrue(w.verify("a", "completed", pkt, Kin.measured))
        self.assertFalse(w.verify("a", "completed", pkt, Kin.measured))
        for token, status, delta in [
            ("b", "completed", 0),
            ("a", "failed", 0),
            ("a", "completed", 0.009),
        ]:
            w.offer(policy, "a", pkt, Kin.measured, 0)
            self.assertFalse(
                w.verify(token, status, dict(pkt, state=cmd(0.1 + delta)), Kin.measured)
            )
