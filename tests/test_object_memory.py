# SPDX-FileCopyrightText: 2026 RoboParty
# SPDX-License-Identifier: GPL-3.0-only
import importlib.util
import unittest

import numpy as np


@unittest.skipUnless(importlib.util.find_spec("cv2"), "wrist extra")
class MemoryTests(unittest.TestCase):
    def setUp(self):
        from examples.object_memory import Scene

        k = np.array([[300, 0, 320], [0, 300, 240], [0, 0, 1]])
        pose = np.diag([1.0, -1.0, -1.0, 1.0])
        pose[2, 3] = 0.5
        self.s = Scene(k, pose, 0.0)

    def observe(self, x, t, color):
        rgb = np.zeros((480, 640, 3), np.uint8)
        depth = np.full((480, 640), 0.5, np.float32)
        rgb[185:207, x : x + 19] = color
        depth[185:207, x : x + 19] = 0.48
        self.s.belt(depth, rgb, t)

    def test_identity_and_expiry(self):
        self.observe(510, 0, (20, 210, 10))
        for k in range(5):
            self.observe(160 + k * 9, 20 + k * 4, (170, 30, 20))
        self.assertIsNone(self.s.match)
        for k in range(5):
            self.observe(160 + k * 9, 60 + k * 4, (20, 210, 10))
        now = self.s.predict(76, 0)
        self.assertGreater(self.s.predict(76, 6)[0], now[0])
        self.assertIsNone(self.s.predict(83, 1))
        with self.assertRaises(ValueError):
            self.observe(180, 76, (20, 210, 10))

    def test_t_fit_and_contact(self):
        from examples.object_memory import push_plan, wrap

        j, i = np.where(
            np.fromfunction(
                lambda y, x: (
                    ((x > 331) & (x < 345) & (abs(y - 240) < 19))
                    | ((abs(y - 240) < 7) & (abs(x - 320) < 24))
                ),
                (480, 640),
            )
        )
        pose = self.s.fit_t(j, i, 0.015)
        self.assertLess(abs(wrap(pose[2])), 0.1)
        self.assertIsNone(push_plan(pose, pose))
        a, b, d = push_plan(pose, pose + np.array([0.25, 0, 0.3]))
        self.assertGreater((b - a) @ d, 0)
        self.assertLess(a[1], pose[1])

    def test_follow_path(self):
        from examples.object_memory import follow_path

        samples = follow_path([0.24, -0.04, 0.835], [0.24, -0.04], [0.004, 0], 0.765)
        self.assertEqual(len(samples), 52)
        self.assertEqual(samples[12][1], 1)
        self.assertEqual(samples[22][1], 0)
        self.assertAlmostEqual(samples[22][0][0] - samples[12][0][0], 0.04)
        self.assertAlmostEqual(samples[-1][0][2], 0.910)
        with self.assertRaises(ValueError):
            follow_path([0.24, 0, 0.835], [0.24, 0], [float("nan"), 0], 0.765)
