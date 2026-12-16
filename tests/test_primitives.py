# SPDX-FileCopyrightText: 2026 RoboParty
# SPDX-License-Identifier: GPL-3.0-only
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from examples.composer import Composer
from examples.primitives import Program, follow_samples, parse, validate
from rua import Command


class Tests(unittest.TestCase):
    def test_reject_macro_and_malformed(self):
        for ops in [
            [],
            [["intercept"]],
            [["align"]],
            [["wait", True]],
            [["xy", 10.5, 20]],
            [["z", 0]],
            [["follow", 10, 4, 9]],
            [["home"]] * 17,
        ]:
            with self.assertRaises(ValueError):
                validate(ops)
        with self.assertRaises(ValueError):
            parse('{"action":"run","ops":[],"ops":[["home"]]}')

    def test_no_implicit_actions(self):
        p = Program([["right"], ["wait", 2], ["open"]])
        s = SimpleNamespace(remaining=[], start=Mock())
        kin = Mock()
        for tick in range(6):
            p.step(s, None, None, tick, kin)
        self.assertEqual([c.args[1] for c in s.start.call_args_list], ["right", "open"])
        self.assertEqual([t for t, _ in p.events], [0, 1, 4])

    def test_single_segment(self):
        samples = list(follow_samples([0.2, 0, 0.07], [0.004, 0], 10, 12, 1, 1))
        self.assertEqual(len(samples), 12)
        self.assertAlmostEqual(samples[-1][0][0], 0.248)
        self.assertEqual(samples[-1][1], 1)
        with self.assertRaises(ValueError):
            list(follow_samples([0, 0, 0.14], [0.004, 0], 5, 5, 1, 0))

    def test_ticket_binding(self):
        with patch("rua.skydive.inspect_runtime"):
            b = Composer()
        b.epoch = 2
        b.log = Mock()
        b.post(Command(2, 0, '{"action":"run","ops":[["down"]]}', 7))
        with self.assertRaises(ValueError):
            b.claim(SimpleNamespace(name="run", epoch=1, id="test-1-7"))
        action = SimpleNamespace(name="run", epoch=2, id="test-2-7")
        self.assertEqual(b.claim(action), (("down",),))
        with self.assertRaises(ValueError):
            b.claim(action)
