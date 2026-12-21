# SPDX-License-Identifier: GPL-3.0-only
import queue
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image

from examples.composer import RecoveryComposer, profile, segment_profile
from examples.feedback import Feedback, preview, velocity
from examples.primitives import Program
from rua import Backend, Command, Policy


class Kin:
    TABLE = 0.0

    @staticmethod
    def measured(state, side):
        xyz = np.asarray(state["pos"])
        return xyz, xyz, np.eye(3)

    @staticmethod
    def ik(side, q, p, r, local=True):
        return p

    @staticmethod
    def fk(side, q):
        return q, np.eye(3)

    @staticmethod
    def world(u, v):
        return np.zeros(2)


class Servo:
    def __init__(self):
        self.side = "right"
        self.cmd = {"pos": [0.0, 0.0, 0.16], "right_ee_joint_state": [1.0]}
        self.remaining = []

    def start(self, state, op, xy, mm=None, target=None):
        start = np.array(state["pos"])
        end = start.copy()
        if op == "target_z":
            end[2] = mm / 1000
        elif op == "move_xy":
            if start[2] > 0.13:
                raise ValueError("outside IK reach")
            end[:2] = target
        else:
            raise ValueError(op)
        steps = max(1, int(np.ceil(np.linalg.norm(end - start) / 0.008)))
        self.remaining = [
            dict(state, pos=p.tolist()) for p in np.linspace(start, end, steps + 1)[1:]
        ]


def scene():
    return SimpleNamespace(piece=None, pad=None, selected=None, motion=None, tracks={})


class Tests(unittest.TestCase):
    def test_path_is_atomic_and_lower_route_reaches_xy(self):
        fb = Feedback()
        s = Servo()
        with self.assertRaises(ValueError):
            preview(s, s.cmd, Kin, np.array([0.1, 0]), 150)
        self.assertEqual(s.remaining, [])
        self.assertEqual(s.cmd["pos"], [0.0, 0.0, 0.16])
        p = Program([["xy", 100, 0]], feedback=fb)
        self.assertFalse(p.step(s, scene(), s.cmd, 0, Kin))
        np.testing.assert_allclose(s.remaining[-1]["pos"], [0.1, 0, 0.115])
        self.assertEqual(fb.events[-1]["kind"], "path_replan")
        self.assertTrue(all(x["pos"][2] >= 0.115 for x in s.remaining))

    def test_never_lower_a_loaded_arm_to_reach(self):
        fb = Feedback()
        s = Servo()
        fb.contact("right", "close", 0.01, 0.3)
        with self.assertRaises(ValueError):
            fb.move(s, s.cmd, Kin, scene(), None, 0, ("xy", 100, 0), 1)
        self.assertFalse(s.remaining)

    def test_contact_requires_corroboration(self):
        f = Feedback()
        f.contact("right", "close", 0.015, 0.301)
        self.assertEqual(
            f.contact("right", "xy", 0.14, 0.298, "likely_empty"), "check grip"
        )
        self.assertEqual(
            f.contact("right", "z", 0.075, 0.299, "likely_empty"), "check grip"
        )
        self.assertEqual(
            f.contact("right", "z", 0.080, 0.299, "likely_held"), "likely held"
        )
        self.assertEqual(f.contact("right", "z", 0.10, 0.004), "slip")
        f.contact("right", "open", 0.10, 1.0)
        self.assertFalse(f.gaps)
        f.contact("right", "close", 0.015, 0.004)
        self.assertEqual(f.contact("right", "z", 0.08, 0.002), "empty")

    def test_failed_lift_stops_before_suffix(self):
        s = Servo()
        s.cmd.update(pos=[0, 0, 0.02], right_ee_joint_state=[0.0])
        f = Feedback()
        f.contact("right", "close", 0.02, 0.0)
        p = Program([["z", 120], ["xy", 120, 0]], feedback=f)
        p.step(s, scene(), s.cmd, 0, Kin)
        s.cmd = s.remaining[-1]
        s.remaining.clear()
        with self.assertRaisesRegex(ValueError, "empty"):
            p.step(s, scene(), s.cmd, 1, Kin)
        self.assertFalse(s.remaining)
        self.assertEqual(p.index, 1)

    def test_motion_observed_and_identity_scoped(self):
        sc = scene()
        sc.selected = 2
        f = Feedback()
        for tick in range(12):
            sc.tracks[2] = {"xy": np.array([0.004 * tick, 0]), "t": tick}
            f.observe(sc, tick)
        np.testing.assert_allclose(sc.motion[1], [0.004, 0])
        self.assertIsNone(velocity([(i, np.zeros(2)) for i in range(6)]))
        with self.assertRaises(ValueError):
            f.observe(sc, 11)
        sc.selected = 3
        sc.motion = None
        f.observe(sc, 12)
        self.assertIsNone(sc.motion)

    def test_crossing_checks_arrival_and_stale_data(self):
        s = Servo()
        s.cmd["pos"] = [0.26, 0, 0.09]
        sc = scene()
        sc.selected = 42
        sc.motion = (np.array([-0.1, 0]), np.array([0.004, 0]), 20)
        f = Feedback()
        with self.assertRaises(ValueError):
            f.intercept(s, s.cmd, Kin, sc, 28, 300, [])
        self.assertFalse(s.remaining)
        f.intercept(s, s.cmd, Kin, sc, 20, 300, [])
        e = f.drain()[0]
        self.assertLess(e["travel"] + 5, e["eta"])
        self.assertEqual(e["kind"], "intercept")
        self.assertEqual(len(f.events), 0)

    def test_release_clearance_requires_unique_recent_support(self):
        f = Feedback()
        f.contact("left", "close", 0.015, 0.3)
        pos = np.array([0.1, 0.12, 0.13])
        h = SimpleNamespace(tick=20, objects={4: (pos[:2], 0.06, None)})
        f.remember_support("left", pos[:2], h, 20)
        self.assertEqual(f.release_height("left", pos, 40, 65), 80)
        self.assertEqual(f.release_height("left", pos, 40, 20), 20)
        self.assertEqual(f.release_height("left", pos, 145, 65), 65)
        h.objects[5] = h.objects[4]
        f.remember_support("left", pos[:2], h, 20)
        self.assertEqual(f.release_height("left", pos, 40, 65), 65)
        self.assertEqual(
            [e["kind"] for e in f.drain()], ["contact", "release_clearance"]
        )

    def test_no_blind_fallback_on_lost_identity(self):
        f = Feedback()
        s = Servo()
        history = Mock()
        history.commit.side_effect = ValueError("target not visible at dispatch")
        with self.assertRaisesRegex(ValueError, "not visible"):
            f.move(s, s.cmd, Kin, scene(), history, 0, ("pixel", 30, 40), 1)
        self.assertFalse(s.remaining)

    def test_retry_match_without_waiting_out_motion_lease(self):
        s = Servo()
        p = Program([["match"], ["open"]], feedback=Feedback())
        sc = scene()
        sc.match = None
        self.assertFalse(p.step(s, sc, s.cmd, 1, Kin))
        with self.assertRaisesRegex(ValueError, "no match yet"):
            p.step(s, sc, s.cmd, 121, Kin)
        self.assertFalse(s.remaining)
        self.assertEqual(p.index, 0)

    def test_replan_uses_new_observation_and_only_verified_receipt(self):
        turns = queue.Queue()
        with patch("rua.skydive.inspect_runtime"):
            b = RecoveryComposer()
        b.connect = lambda *args: Backend.connect(b, *args)
        b.present = lambda i, image, phase: b.show(i, image)
        b.event = lambda kind, **data: turns.put((b.ticket, data["text"]))
        cfg = segment_profile(profile())
        with (
            tempfile.TemporaryDirectory() as d,
            Policy(cfg, b, output=d, settle_seconds=0) as p,
        ):
            p.reset("test")
            self.assertTrue(p.connected.wait(2))
            frames = {k: Image.new("RGB", (64, 48)) for k in cfg.cameras}
            time.sleep(0.04)
            p.submit(1, frames)
            ticket, _ = turns.get(timeout=2)
            b.post(
                Command(
                    b.epoch,
                    time.monotonic(),
                    '{"action":"run","ops":[["right"]]}',
                    ticket,
                )
            )
            p.wait_ready(p.run_id, 2)
            a = p.poll()
            self.assertIsNotNone(a)
            b.claim(a)
            with self.assertRaises(ValueError):
                p.feedback("foreign", "failed", "forbidden")
            self.assertIsNone(b.failure)
            p.feedback(a.id, "failed", "no reach")
            with self.assertRaises(queue.Empty):
                turns.get(timeout=0.1)
            p.submit(2, frames)
            _, text = turns.get(timeout=2)
            self.assertIn("Replan from current observation", text)
            self.assertIn("no reach", text)
            self.assertNotIn("forbidden", text)

    def test_failed_segment_cannot_repeat(self):
        with patch("rua.skydive.inspect_runtime"):
            b = RecoveryComposer()
        b.epoch = 1
        b.log = Mock()
        a = SimpleNamespace(id="test-1-1", name="run", epoch=1)
        raw = '{"action":"run","ops":[["z",80]]}'
        b.post(Command(1, 0, raw, 1))
        b.events.get_nowait()
        b.claim(a)
        b.receipt("foreign", "failed", "ignored")
        self.assertIsNone(b.failure)
        b.receipt(a.id, "failed", "outside reach")
        b.post(Command(1, 0, raw, 2))
        self.assertEqual(b.events.get_nowait().payload, {})
        self.assertNotIn((1, 2), b.programs)
        b.post(Command(1, 0, '{"action":"run","ops":[["z",70]]}', 3))
        self.assertEqual(b.events.get_nowait().payload, {"action": "run"})
