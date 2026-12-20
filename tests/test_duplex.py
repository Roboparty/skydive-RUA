# SPDX-License-Identifier: GPL-3.0-only
import importlib.util
import io
import json
import queue
import threading
import time
import unittest
from unittest.mock import Mock, patch

import numpy as np

from rua import Skydive
from rua.media import Peer, opus_packet
from rua.voice import Voice


class Duplex(unittest.TestCase):
    def test_platform_error_is_terminal_and_sanitized(self):
        with (
            patch("rua.skydive.inspect_runtime"),
            patch("rua.skydive.Peer") as worker,
            patch("rua.skydive.signal"),
        ):
            b = Skydive()

            def reject(_):
                b.receive(
                    {
                        "type": "error",
                        "error": {
                            "code": "invalid_value",
                            "param": "session.computer.platform",
                            "message": "private",
                        },
                    },
                    time.monotonic(),
                )

            worker.return_value.send.side_effect = reject
            log = Mock()
            with self.assertRaisesRegex(RuntimeError, "session.computer.platform"):
                b.connect("demo", 1, log)
            self.assertNotIn("private", str(log.call_args_list))
            b.close()

    def test_control_does_not_wait_for_audio_sink(self):
        peer = Peer.__new__(Peer)
        peer.incoming = queue.Queue(2)
        peer.dead = threading.Event()
        blocked = threading.Event()
        release = threading.Event()
        peer.on_audio = lambda *_: (blocked.set(), release.wait(2))
        peer.on_packet = Mock()
        peer.incoming.put(({}, time.monotonic()))
        thread = threading.Thread(target=peer.play, daemon=True)
        thread.start()
        try:
            self.assertTrue(blocked.wait(1))
            packets = [{"kind": "audio", "payload": "AA=="}] * 8 + [
                {"kind": "dc_recv", "raw": '{"type":"computer.stop"}'}
            ]
            peer.proc = Mock(
                stdout=io.BytesIO(
                    b"".join(json.dumps(m).encode() + b"\n" for m in packets)
                )
            )
            peer.read()
            self.assertTrue(peer.incoming.full())
            self.assertEqual(peer.on_packet.call_args.args[0]["type"], "computer.stop")
        finally:
            peer.dead.set()
            release.set()
            thread.join(1)

    @unittest.skipUnless(importlib.util.find_spec("av"), "voice extra")
    def test_pcm_opus_playout_and_barge(self):
        voice = Voice()
        b = Mock(start=11)
        b.dead.is_set.return_value = b.interrupt.is_set.return_value = False
        p = Mock(backend=b, lock=threading.RLock())
        p.stop_event.is_set.return_value = False
        tone = (9000 * np.sin(np.arange(480) * 0.12)).astype("<i2").tobytes()
        with self.assertRaises(ValueError):
            voice.push(p, b"")
        for i in range(3):
            voice.push(p, tone)
            data = b.send_audio.call_args.args[0]
            opus_packet(data)
            voice.receive(
                data,
                dict(
                    session=11, sequence=(65535 + i) % 65536, received=time.monotonic()
                ),
            )
        self.assertTrue(any(voice.read(b)))
        size = len(voice.playout)
        voice.receive(data, dict(session=11, sequence=1, received=time.monotonic()))
        self.assertEqual(size, len(voice.playout))
        voice.push(p, tone)
        p.speech.assert_called_once_with(True)
        self.assertEqual(voice.read(b), bytes(960))
        for _ in range(18):
            voice.push(p, bytes(960))
        p.speech.assert_called_with(False)
        self.assertTrue(voice.finished.is_set())
        p.resume.assert_not_called()
        voice.playout.append((10, voice.generation, time.monotonic(), tone))
        self.assertEqual(voice.read(b), bytes(960))
