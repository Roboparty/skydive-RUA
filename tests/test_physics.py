# SPDX-FileCopyrightText: 2026 RoboParty
# SPDX-License-Identifier: GPL-3.0-only
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np

from examples.physics import checked, tune
from examples.primitives import Program, validate


class PhysicsTests(unittest.TestCase):
    def test_intent(self):
        for old, new in [
            (("left",), ("right",)),
            (("follow", 8, 20, 1), ("follow", 6, 18, 0)),
            (("remember", 2), ("remember", 3)),
            (("close",), ("open",)),
            (("xy", 30, 0), ("xy", 1, 2, 3)),
        ]:
            with self.assertRaises(ValueError):
                checked(old, new)

    def test_small_ascent_keeps_direction(self):
        motion = (np.zeros(2), np.array([4, 0]))
        revised = tune(
            ("follow", 14, 10, -1), [], np.array([200, 0, 10]), "right", 0.2, 18, motion
        )
        self.assertEqual(revised[1], 14)
        self.assertEqual(revised[-1], -1)

    def test_clearance(self):
        p = np.array([300, -100, 120])
        for opening, expected in [(1, 11), (0, 6)]:
            self.assertEqual(
                tune(("z", 10), [], p, "right", opening, 15), ("z", expected)
            )
        self.assertEqual(tune(("z", 10), [], p, "right", 0), ("z", 10))

    def test_segment_speed_and_jaw(self):
        p = np.array([250, -80, 80])
        row = tune(
            ("follow", 12, 5, 1), [], p, "right", 1, 18, (np.zeros(2), np.array([4, 0]))
        )
        self.assertEqual(row[3], 1)
        self.assertLess(row[1], 12)
        self.assertLessEqual(np.hypot((row[1] - 80) / row[2], 4), 8.7)
        validate([row])

    def test_feasible_candidates(self):
        p = np.array([300, -80, 80])
        row = tune(("xy", 0, -80), [], p, "right", 0, feasible=lambda q: q[0] >= 90)
        self.assertGreaterEqual(row[1], 90)
        self.assertLess(row[1], 300)
        row = tune(
            ("lead", 0),
            [("follow", 10, 20, 1)],
            p,
            "right",
            1,
            motion=(np.array([-300, -80]), np.array([4, 0])),
            feasible=lambda q: True,
        )
        self.assertTrue(0 < row[1] < 400)

    def test_opt_in_and_no_extra_motion(self):
        s = SimpleNamespace(
            side="left", remaining=[], cmd={"left_ee_joint_state": [1]}, start=Mock()
        )
        scene = SimpleNamespace(
            motion=None,
            piece=np.array([-0.2, 0, 0]),
            pad=np.array([0, 0, 1]),
            fresh=0,
            surface_mm=15,
        )
        kin = Mock(TABLE=0.765)
        kin.measured.return_value = (None, np.array([-0.2, 0, 0.9]), None)
        for enabled, h in [(False, 10), (True, 11)]:
            p = Program([["z", 10]], optimize_parameters=enabled)
            self.assertFalse(p.step(s, scene, None, 0, kin))
            self.assertTrue(p.step(s, scene, None, 1, kin))
            self.assertEqual(len(p.events), 1)
            self.assertEqual(p.revisions[0][2], ("z", h))
            self.assertEqual(s.start.call_args.args[-1], h)
