# SPDX-FileCopyrightText: 2026 RoboParty
# SPDX-License-Identifier: GPL-3.0-only
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from rua import Command, Control, Observation, Policy, Profile, Skydive, VisionCallback
from rua.panel import board
from rua.policy import resolve_command
from rua.serve import parsed_profile

DIRECT = Profile(
    ("head",),
    (Control("close", "Close grip"),),
    "Test gripper",
    ("head",),
    direct=True,
    z_steps_mm=(-10, 10),
)
OBS = Observation(1, 0, {"head": Image.new("RGB", (640, 480))})


def wait_for(fn):
    limit = time.monotonic() + 2
    while time.monotonic() < limit:
        result = fn()
        if result:
            return result
        time.sleep(0.01)
    raise AssertionError("deadline")


class DirectTests(unittest.TestCase):
    def test_camera_native(self):
        _, zones = board(DIRECT, OBS, "READY", 1, "")
        self.assertEqual(zones, [])
        self.assertEqual(
            resolve_command(DIRECT, OBS, '{"action":"move_xy","x":639,"y":479}'),
            ("move_xy", "head", (639, 479), None),
        )
        self.assertEqual(
            resolve_command(DIRECT, OBS, {"action": "move_z", "mm": -10}),
            ("move_z", None, None, -10),
        )
        self.assertEqual(
            resolve_command(DIRECT, OBS, {"action": "close"}),
            ("close", None, None, None),
        )

    def test_invalid_outputs(self):
        for value in [
            "some text",
            '{"action":"close","action":"done"}',
            [{"action": "close"}],
            {"action": "open"},
            {"action": "close", "x": 5},
            {"action": "move_xy", "x": 640, "y": 23},
            {"action": "move_xy", "x": False, "y": 23},
            {"action": "move_xy", "x": 0, "y": -1},
            {"action": "move_z", "mm": 100},
            {"action": "move_z", "mm": 10.0},
            {"action": "move_z", "mm": "10"},
            {"x": 500, "y": 600},
        ]:
            with self.subTest(value=value):
                self.assertIsNone(resolve_command(DIRECT, OBS, value))

    def test_single_prediction(self):
        replies = iter(
            [{"action": "move_xy", "x": 120, "y": 250}, {"action": "move_z", "mm": 10}]
        )

        def predict(prompt, turn, frame):
            self.assertNotIn("click", turn)
            return next(replies)

        with (
            tempfile.TemporaryDirectory() as tmp,
            Policy(
                DIRECT,
                VisionCallback(predict),
                lookahead=True,
                settle_seconds=0,
                output=tmp,
            ) as p,
        ):
            p.reset("test")
            self.assertTrue(p.connected.wait(1))
            wait_for(lambda: time.monotonic() > p.barrier)
            p.submit(1, OBS.images)
            a = wait_for(p.poll)
            self.assertEqual(a.xy, (120, 250))
            self.assertTrue(p.predict_next(a.id, "will reach target"))
            wait_for(lambda: p.pending)
            self.assertIsNone(p.poll())
            p.feedback(a.id, "completed", endpoint_ok=True)
            b = p.poll()
            self.assertEqual(b.wire(time.monotonic())["mm"], 10)
            self.assertIsNone(b.xy)

    def test_direct_skydive_text_is_only_data(self):
        with patch("rua.skydive.inspect_runtime"):
            b = Skydive()
        b.direct = True
        b.log = Mock()
        b.phase = "READY"
        b.ticket = 1
        b.blocked = False
        b.sent_at = now = time.monotonic()
        self.assertFalse(b.command({"type": "computer.click", "x": 7, "y": 5}, now))
        msg = {"type": "computer.text", "text": '{"action":"close"}'}
        self.assertTrue(b.command(msg, now))
        self.assertFalse(b.command(msg, now))
        event = b.events.get_nowait()
        self.assertIsInstance(event, Command)
        self.assertEqual(event.payload, msg["text"])

    def test_http_profile(self):
        p = parsed_profile(
            {
                "cameras": ["head"],
                "controls": [],
                "clickable": ["head"],
                "help": "test",
                "direct": True,
                "z_steps_mm": [-40, 40],
            }
        )
        self.assertEqual(p.z_steps_mm, (-40, 40))
        with self.assertRaises(ValueError):
            Profile(("a", "b"), (), "test", ("a", "b"), direct=True)
