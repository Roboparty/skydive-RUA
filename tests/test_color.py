# SPDX-FileCopyrightText: 2026 RoboParty
# SPDX-License-Identifier: GPL-3.0-only

import unittest

from PIL import Image, ImageDraw

from examples.color import ColorBackend, locate


class ColorTests(unittest.TestCase):
    def test_centers_and_distractors(self):
        image = Image.new("RGB", (1280, 720), "black")
        draw = ImageDraw.Draw(image)
        for i, color in enumerate(("RED", "BLUE", "GREEN", "YELLOW")):
            x = 110 + i * 120
            draw.ellipse((x - 24, 276, x + 24, 324), fill=color)
            draw.rectangle((800, 100 + i * 100, 900, 190 + i * 100), fill=color)
            self.assertEqual(locate(image, color), (x, 300))

    def test_missing_color(self):
        with self.assertRaises(ValueError):
            locate(Image.new("RGB", (1280, 720)), "RED")

    def test_goal_replacement(self):
        backend = ColorBackend()
        backend.connect(
            "GOAL: RED, BLUE\nLATEST CORRECTION: Replace the goal. GREEN, YELLOW",
            2,
            lambda *args: None,
        )
        self.assertEqual(backend.order, ["GREEN", "YELLOW"])
