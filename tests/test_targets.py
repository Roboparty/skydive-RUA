# SPDX-FileCopyrightText: 2026 RoboParty
# SPDX-License-Identifier: GPL-3.0-only
import importlib.util
import queue
import time
import unittest
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image

from examples.cartesian import plan_xyz
from rua import Backend, Command, Policy, Profile
from rua.policy import resolve_command


class Stream(Backend):
    streaming = True

    def __init__(self):
        super().__init__()
        self.calls = queue.Queue()

    def ask(self, ticket, text, image):
        self.calls.put((ticket, self.epoch))


class TestTargets(unittest.TestCase):
    def test_bounds_and_payload(self):
        profile = Profile(("eye",), (), "Z", direct=True, target_z_mm=(3, 240))
        for mm in [3, 127, 240, 2, 241, False, 12.0, None]:
            cmd = {"action": "target_z", "mm": mm}
            result = resolve_command(profile, None, cmd)
            self.assertEqual(result is not None, type(mm) is int and 3 <= mm <= 240)
        with self.assertRaises(ValueError):
            Profile(("eye",), (), "Z", direct=True, target_z_mm=(3, 3))

    def test_path(self):
        pos = np.zeros(3)
        goal = np.array([0, 0, 0.125])
        path = plan_xyz(pos, goal, pos, lambda q, p: p, lambda q: q, lambda p: True)
        np.testing.assert_allclose(path[-1], goal)
        self.assertLessEqual(np.max(np.abs(np.diff([pos] + path, axis=0))), 0.009)
        with self.assertRaises(ValueError):
            plan_xyz(
                pos,
                goal,
                pos,
                lambda q, p: p,
                lambda q: q,
                lambda p: not 0.03 < p[2] < 0.09,
            )

    def test_idle_reconnect_and_generation(self):
        profile = Profile(
            ("eye",),
            (),
            "Z",
            direct=True,
            target_z_mm=(3, 240),
            idle_seconds=0.25,
            max_age=3,
        )
        b = Stream()
        with (
            TemporaryDirectory() as tmp,
            Policy(profile, b, output=tmp, settle_seconds=0) as p,
        ):
            p.reset("move")
            self.assertTrue(p.connected.wait(1))
            time.sleep(0.04)
            p.submit(1, {"eye": Image.new("RGB", (40, 40))})
            ticket, epoch = b.calls.get(timeout=1)
            self.assertEqual(b.calls.get(timeout=1), (-1, epoch))
            end = time.monotonic() + 1
            while p.epoch == epoch and time.monotonic() < end:
                time.sleep(0.01)
            self.assertGreater(p.epoch, epoch)
            self.assertTrue(p.connected.wait(1))
            time.sleep(0.04)
            p.submit(2, {"eye": Image.new("RGB", (40, 40))})
            t2, e2 = b.calls.get(timeout=1)
            b.post(
                Command(
                    epoch, time.monotonic(), {"action": "target_z", "mm": 3}, ticket
                )
            )
            b.post(Command(e2, time.monotonic(), {"action": "target_z", "mm": 100}, t2))
            time.sleep(0.12)
            action = p.poll()
            self.assertEqual(action.mm, 100)
            time.sleep(0.54)
            self.assertTrue(p.valid(action.id))
            self.assertTrue(b.calls.empty())

    @unittest.skipUnless(importlib.util.find_spec("cv2"), "wrist extra")
    def test_grip_then_slip(self):
        from examples.wrist_track import WristTrack

        t = WristTrack()
        a = np.random.default_rng(4).integers(25, 230, (480, 640, 3), dtype=np.uint8)
        im = Image.fromarray(a)
        t.update(im, 10, 0.2, "close")
        self.assertEqual(t.update(im, 45, 0.2)["state"], "likely_held")
        moved = Image.fromarray(np.roll(a, 42, axis=1))
        first = t.update(moved, 48, 0.02)
        self.assertGreater(first["shift_px"], 35)
        self.assertEqual(t.update(moved, 49, 0.02)["state"], "possible_slip")
        self.assertEqual(t.update(moved, 49, 1, "open"), {})
        self.assertEqual(
            t.update(Image.new("RGB", (640, 480)), 10, 0.2, "close")["state"],
            "uncertain",
        )
