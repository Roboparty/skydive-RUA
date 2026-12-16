# SPDX-FileCopyrightText: 2026 RoboParty
# SPDX-License-Identifier: GPL-3.0-only

import importlib.util
import os
import unittest
from unittest.mock import patch

from PIL import Image

from rua.runtime import inspect_runtime
from rua.screen import ScreenEncoder


class ScreenTests(unittest.TestCase):
    def test_release_worker_not_selected_for_new_protocol(self):
        with patch.dict(os.environ, {"RUA_DIRECT_H264": "1", "RUA_DAEMON": ""}):
            with self.assertRaisesRegex(RuntimeError, "source build"):
                inspect_runtime()

    @unittest.skipUnless(importlib.util.find_spec("av"), "optional video extra")
    def test_direct_h264_changes_and_repeats(self):
        import av

        encoder = ScreenEncoder()
        with self.assertRaises(ValueError):
            encoder.encode(None)
        with self.assertRaises(ValueError):
            encoder.encode(Image.new("RGB", (32, 32)))
        decoder = av.CodecContext.create("h264", "r")
        for i in range(27):
            white = 1 <= i < 24
            frame = None
            if i in (0, 1, 24):
                frame = Image.new("RGB", (1280, 720), "white" if white else "black")
            packet = encoder.encode(frame)
            self.assertTrue(packet.startswith(b"\x00\x00\x00\x01"))
            decoded, = decoder.decode(av.Packet(packet))
            self.assertEqual((decoded.width, decoded.height), (1280, 720))
            self.assertEqual(decoded.to_image().getpixel((640, 360))[0] > 128, white)
