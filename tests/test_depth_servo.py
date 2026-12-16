# SPDX-FileCopyrightText: 2026 RoboParty
# SPDX-License-Identifier: GPL-3.0-only
import importlib.util
import unittest

import numpy as np


@unittest.skipUnless(importlib.util.find_spec("cv2"), "wrist extra")
class SurfaceTests(unittest.TestCase):
    def setUp(self):
        from examples.depth_servo import VisualServo, locate

        self.V = VisualServo
        self.k = np.array([[500, 0, 100], [0, 500, 100], [0, 0, 1]])
        self.pose = np.diag([1.0, -1.0, -1.0, 1.0])
        self.pose[2, 3] = 0.5
        self.find = lambda d: locate(d, [0.0, 0.0], self.k, self.pose, 0.0)
        self.d = np.full((200, 200), 0.5, np.float32)

    def test_geometry_and_occlusion(self):
        self.assertIsNone(self.find(self.d))
        self.d[85:116, 95:126] = 0.46
        c, h, n = self.find(self.d)
        self.assertGreaterEqual(n, 30)
        np.testing.assert_allclose(c, [0.0092, 0], atol=0.001)
        self.assertAlmostEqual(h, 0.04, places=5)
        self.d.fill(np.nan)
        self.assertIsNone(self.find(self.d))

    def test_ambiguity(self):
        self.d[92:109, 78:96] = 0.46
        self.d[92:109, 105:123] = 0.46
        self.assertIsNone(self.find(self.d))

    def test_tracking(self):
        for mode in ("snap", "loop"):
            v = self.V([0, 0], mode)
            self.assertEqual(v.update((np.zeros(2), 0.035, 60)), "locked")
            for _ in range(10):
                v.update((np.array([0.005, 0]), 0.035, 60))
            self.assertEqual(
                v.update((np.array([-0.012, 0]), 0.035, 60)), "identity_change"
            )
            self.assertEqual(v.update(None), "occluded")
            corr = v.correction(np.zeros(2), [0, 0], [0, 0])
            self.assertAlmostEqual(corr[0], 0.004 if mode == "loop" else 0)
