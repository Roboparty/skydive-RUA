# SPDX-License-Identifier: GPL-3.0-only
import json
import queue
import tempfile
import time
import unittest
from dataclasses import replace
from threading import Event
from unittest.mock import patch

import numpy as np
from PIL import Image

from examples.composer import DeltaComposer, SegmentComposer, profile, segment_profile
from examples.stream_control import ContinuousControl
from rua import Command, Policy


def wait(fn):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        result = fn()
        if result:
            return result
        time.sleep(0.01)
    raise AssertionError("deadline")


class Wire(SegmentComposer):
    def __init__(self):
        with patch("rua.skydive.inspect_runtime"):
            super().__init__()
        self.turns = queue.Queue()

    def connect(self, task, epoch, log):
        from rua import Backend

        Backend.connect(self, task, epoch, log)

    def present(self, frame, im, phase):
        self.last_encoded = frame

    def ask(self, ticket, text, im):
        self.turns.put((ticket, text))

    def reply(self, ticket, ops):
        payload = json.dumps({"action": "run", "ops": ops})
        self.post(Command(self.epoch, time.monotonic(), payload, ticket))


def measure(state, side):
    return None, np.array([state, 0, 0.1]), np.eye(3)


class Segments(unittest.TestCase):
    def start(self, backend, monitor=0.25, idle=3):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pi = Policy(
            replace(segment_profile(profile()), idle_seconds=idle),
            backend,
            output=tmp.name,
            lookahead=True,
            monitor_seconds=monitor,
            settle_seconds=0,
        )
        self.addCleanup(self.pi.close)
        self.pi.reset("move twice")
        self.assertTrue(self.pi.connected.wait(1))
        self.control = ContinuousControl(self.pi, measure, 0)
        self.images = {k: Image.new("RGB", (80, 60)) for k in self.pi.profile.cameras}
        time.sleep(0.04)
        self.frame(1)

    def frame(self, n, active=None, ack=None, state=0.1):
        return self.control.update(
            dict(
                n=n,
                stamp=n * 0.1,
                side="right",
                state=state,
                ack=ack,
                active=active,
                tail="xy",
                target=0.1,
                remaining=6,
            ),
            self.images,
            "in transit",
        )

    def first(self):
        b = Wire()
        self.start(b)
        b.reply(b.turns.get(timeout=2)[0], [["right"], ["xy", 100, 0]])
        a = wait(self.pi.poll)
        self.assertEqual(b.claim(a)[1], ("xy", 100, 0))
        return b, a

    def test_stream_before_receipt(self):
        b, a = self.first()
        self.frame(2, a.id)
        ticket, prompt = b.turns.get(timeout=2)
        self.assertIn("Predict", prompt)
        b.reply(ticket, [["z", 120]])
        wait(lambda: self.pi.pending)
        self.assertIsNone(self.pi.poll())
        self.assertFalse(self.frame(2, a.id))
        self.frame(3, ack=dict(id=a.id, result="completed"))
        self.assertEqual(b.claim(wait(self.pi.poll)), (("z", 120),))

    def test_reject_diverged_endpoint(self):
        b, a = self.first()
        self.frame(2, a.id)
        b.reply(b.turns.get(timeout=2)[0], [["close"]])
        wait(lambda: self.pi.pending)
        self.frame(3, ack=dict(id=a.id, result="completed"), state=0.15)
        self.assertIsNone(self.pi.poll())
        self.assertIsNone(self.pi.pending)

    def test_monitor_fresh_frames_and_cancel(self):
        b, a = self.first()
        time.sleep(0.3)
        self.assertTrue(b.turns.empty())
        self.frame(2)
        ticket, prompt = b.turns.get(timeout=1)
        self.assertEqual(ticket, -1)
        self.assertIn("cancel", prompt)
        time.sleep(0.3)
        self.assertTrue(b.turns.empty())
        b.post(Command(b.epoch, time.monotonic(), '{"action":"cancel"}', None))
        wait(lambda: not self.pi.valid(a.id))

    def test_budget_retains_instruction_and_newest_receipt(self):
        b = Wire()
        self.start(b)
        with self.pi.lock:
            self.pi.goal = "Remember and match objects on the conveyor."
            self.pi.history.extend(["old" + "x" * 135] * 5 + ["new"])
            self.pi.correction = "operator override"
            prompt = self.pi._prompt()
        self.assertLessEqual(len(prompt.encode()), 2048)
        self.assertIn(self.pi.goal, prompt)
        self.assertIn("operator override", prompt)
        self.assertIn("new", prompt)

    def test_idle_timer_excludes_motion_after_failure(self):
        b = Wire()
        self.start(b, idle=0.25)
        b.reply(b.turns.get(timeout=2)[0], [["right"]])
        a = wait(self.pi.poll)
        time.sleep(0.6)
        self.frame(2, ack=dict(id=a.id, result="failed"))
        time.sleep(0.04)
        self.frame(3)
        self.assertGreater(b.turns.get(timeout=1)[0], 0)
        self.assertEqual(self.pi.epoch, 1)

    def test_no_truncation(self):
        b = Wire()
        self.start(b)
        b.reply(b.turns.get(timeout=2)[0], [["home"]] * 5)
        b.reply(b.turns.get(timeout=2)[0], [["left"]])
        self.assertEqual(b.claim(wait(self.pi.poll)), (("left",),))

    def test_fragmented_sdk_output(self):
        splitting, release, closed = Event(), Event(), Event()

        def stream(*args):
            try:
                yield '{"action":"run","ops":[["right"],'
                splitting.set()
                release.wait(2)
                yield '["open"]]}\n'
                self.fail("read past first record")
            finally:
                closed.set()

        b = DeltaComposer(stream)
        self.start(b, None)
        self.assertTrue(splitting.wait(1))
        self.assertIsNone(self.pi.poll())
        release.set()
        a = wait(self.pi.poll)
        self.assertTrue(closed.is_set())
        self.assertEqual(b.claim(a), (("right",), ("open",)))
