# SPDX-FileCopyrightText: 2026 RoboParty
# SPDX-License-Identifier: GPL-3.0-only

import base64
import http.client
import json
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from rua import Backend, Click, Control, Policy, Profile, Skydive
from rua.media import MAX_AUDIO_PACKET, opus_packet
from rua.providers import jpeg
from rua.serve import serve
from rua.signaling import signal
from rua.skydive import coordinate


class FakeCamera(Backend):
    def ask(self, ticket, text, im):
        self.post(Click(self.epoch, time.monotonic(), 1100, 150, ticket))


class SessionTests(unittest.TestCase):
    def test_opus_audio_packet_validation(self):
        self.assertEqual(opus_packet(b"\xf8\xff\xfe"), b"A\xf8\xff\xfe")
        self.assertEqual(opus_packet(bytearray(b"\xf8\xff\xfe")), b"A\xf8\xff\xfe")
        with self.assertRaises(TypeError):
            opus_packet("abc")
        with self.assertRaises(ValueError):
            opus_packet(b"")
        with self.assertRaises(ValueError):
            opus_packet(b"x" * (MAX_AUDIO_PACKET + 1))

    def test_skydive_audio_input_and_output_hooks(self):
        output = Mock()
        with (
            patch("rua.skydive.inspect_runtime"),
            patch("rua.skydive.subprocess.run") as probe,
        ):
            probe.return_value = Mock(stdout=b"", returncode=0)
            with self.assertRaisesRegex(RuntimeError, "source build"):
                Skydive(audio=True)
            probe.return_value = Mock(stdout=b"opus-20ms", returncode=0)
            backend = Skydive(audio_output=output)
        backend.log = Mock()
        backend.peer = Mock()
        backend.start = time.monotonic()
        backend.blocked = False
        backend.opened = threading.Event()
        self.assertFalse(backend.send_audio(b"opus"))
        backend.opened.set()
        backend.peer.audio.return_value = True
        self.assertTrue(backend.send_audio(b"opus"))
        backend.peer.audio.assert_called_once_with(b"opus")

        payload = b"remote-opus"
        backend.receive_audio(
            {
                "kind": "audio",
                "codec": "audio/opus",
                "timestamp": 42,
                "payload": base64.b64encode(payload).decode(),
            },
            time.monotonic(),
        )
        output.assert_called_once()
        self.assertEqual(output.call_args.args[0], payload)
        backend.receive_audio({"kind": "audio", "payload": "%%%"}, time.monotonic())
        self.assertEqual(output.call_count, 1)

    def test_two_episodes(self):
        with (
            tempfile.TemporaryDirectory() as d,
            Policy(
                Profile(("eye",), (Control("go", "Go"),), "test"),
                FakeCamera(),
                output=d,
            ) as p,
            serve(p, "t" * 32, persistent=True) as server,
        ):
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()

            def call(episode, op, **data):
                c = http.client.HTTPConnection(*server.server_address, timeout=4)
                try:
                    c.request(
                        "POST",
                        "/v1/" + op,
                        json.dumps(dict(episode=episode, **data)),
                        {"Authorization": "Bearer " + "t" * 32},
                    )
                    r = c.getresponse()
                    value = json.loads(r.read())
                    return value["result"] if r.status == 200 else r.status
                finally:
                    c.close()

            try:
                run = p.reset("finish")
                self.assertEqual(call(run, "reset", goal="early"), 400)
                for i in range(2):
                    if i:
                        old = run
                        run = call(old, "reset", goal="again")
                        self.assertEqual(call(old, "stop"), 400)
                        self.assertNotEqual(old, run)
                    self.assertTrue(p.connected.wait(2))
                    time.sleep(0.04)  # capture after the connection barrier
                    image = base64.b64encode(jpeg(Image.new("RGB", (40, 40)))).decode()
                    self.assertTrue(
                        call(
                            run,
                            "observe",
                            seq=1,
                            images={"eye": image},
                            captured=time.monotonic(),
                        )
                    )
                    until = time.monotonic() + 2
                    while time.monotonic() < until:
                        action = call(run, "action")
                        if action:
                            break
                        time.sleep(0.03)
                    self.assertEqual(action["name"], "done")
                    self.assertTrue(
                        call(run, "ack", id=action["id"], result="completed")
                    )
                    self.assertTrue(call(run, "status")["stopped"])
            finally:
                server.shutdown()
                thread.join()

    def test_signal_does_not_retry_post(self):
        with (
            patch("rua.signaling.headers", return_value={}),
            patch("rua.signaling.http.client.HTTPSConnection") as create,
        ):
            client = create.return_value
            client.connect.side_effect = [ConnectionResetError(), None]
            client.request.side_effect = ConnectionResetError()
            with self.assertRaises(ConnectionError):
                signal("mock", "demo", False)
            self.assertEqual(client.connect.call_count, 2)
            self.assertEqual(client.request.call_count, 1)

    def test_no_desktop_commands_or_replays(self):
        with patch("rua.skydive.inspect_runtime"):
            b = Skydive()
        b.opened = threading.Event()
        b.opened.set()
        b.blocked = False
        b.pointer = (0, 0)
        b.phase = "READY"
        b.start = b.sent_at = time.monotonic()
        b.seen = set()
        b.ticket = 4
        b.event = Mock()

        def ready(i, kind):
            return {
                "op": "ready",
                "command_id": str(i),
                "command": {"type": kind, "x": 321, "y": 197},
            }

        click = ready(1, "computer.click")
        packet = {
            "type": "computer.commands",
            "updates": [
                ready(0, "computer.text"),
                click,
                click,
                ready(2, "computer.click"),
            ],
        }
        b.receive(packet, time.monotonic())
        self.assertEqual(
            [x["status"] for x in b.event.call_args.kwargs["results"]],
            ["failed", "succeeded", "failed"],
        )
        self.assertEqual(b.events.get_nowait().ticket, 4)
        b.ticket = 5
        b.receive(packet, time.monotonic())
        self.assertTrue(b.events.empty())
        b.phase = "MOVING"
        self.assertFalse(b.command(click["command"], time.monotonic()))
        self.assertTrue(
            b.command({"type": "computer.click", "x": 1100, "y": 640}, time.monotonic())
        )
        self.assertFalse(
            b.command({"type": "computer.click", "x": 1100, "y": 640}, b.sent_at + 3)
        )

    def test_bounded_coordinates(self):
        self.assertEqual(coordinate({"relative": -3}, 10, 100), 7)
        self.assertEqual(coordinate({"absolute": 30}, 10, 100), 30)
        for v in [-1, 100, True, {}, float("nan")]:
            with self.assertRaises(ValueError):
                coordinate(v, 0, 100)
