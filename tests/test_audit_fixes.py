# SPDX-FileCopyrightText: 2026 RoboParty
# SPDX-License-Identifier: GPL-3.0-only

import http.client
import json
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PIL import Image

from rua import Control, Policy, Profile, VisionChat
from rua.providers import extract_json_text, parse_click_json
from rua.serve import serve

CLICK_PROFILE = Profile(
    ("top",),
    (Control("lift", "Lift"),),
    "test arm",
    ("top",),
    max_age=2.5,
    inference_timeout=0.35,
)

DIRECT_PROFILE = Profile(
    ("head",),
    (Control("close", "Close grip"),),
    "test direct arm",
    ("head",),
    direct=True,
    z_steps_mm=(-40, -10, 10, 40),
    max_age=3.0,
    inference_timeout=0.5,
)


def img(cam="top", c="white"):
    return {cam: Image.new("RGB", (160, 80), c)}


def until(fn, t=3.0):
    end = time.monotonic() + t
    while time.monotonic() < end:
        x = fn()
        if x:
            return x
        time.sleep(0.015)
    raise AssertionError("deadline")


class AuditFixTests(unittest.TestCase):
    def test_extract_and_parse_json_variants(self):
        self.assertEqual(parse_click_json('{"x": 420, "y": 305}'), (420, 305))
        self.assertEqual(
            parse_click_json('```json\n{"x": 100, "y": 200}\n```'), (100, 200)
        )
        self.assertEqual(
            parse_click_json(
                '<think>ignore {"x": 10, "y": 20}</think>\nFinal: {"x": 1005.4, "y": 91.6}'
            ),
            (1005, 92),
        )
        self.assertEqual(
            parse_click_json(
                [{"type": "text", "text": 'Click {"x": 500, "y": 300}.'}]
            ),
            (500, 300),
        )
        self.assertEqual(
            extract_json_text(
                '<think>lower hand</think>\n```json\n{"action":"move_z","mm":-10}\n```'
            ),
            '{"action":"move_z","mm":-10}',
        )
        for bad in (
            '{"x": true, "y": 100}',
            '{"x": -1, "y": 100}',
            '{"x": 1280, "y": 100}',
            "no json",
            None,
        ):
            with self.assertRaises(ValueError):
                parse_click_json(bad)

    def test_vision_chat_click_mode_survives_parse_error_and_has_zone_hints(self):
        replies = [
            "thinking out loud without json...",
            '<think>hit Lift</think>\n```json\n{"x": 1020, "y": 90}\n```',
        ]
        seen = []

        class Mock(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                seen.append(body)
                idx = min(len(seen) - 1, len(replies) - 1)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(
                    json.dumps(
                        {
                            "choices": [{"message": {"content": replies[idx]}}],
                            "usage": {
                                "prompt_tokens": 100,
                                "completion_tokens": 20,
                                "total_tokens": 120,
                            },
                        }
                    ).encode()
                )

        s = ThreadingHTTPServer(("127.0.0.1", 0), Mock)
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        threading.Thread(target=s.serve_forever, daemon=True).start()

        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        vc = VisionChat(
            f"http://127.0.0.1:{s.server_port}/v1",
            "mock-vlm",
            "",
            options={"temperature": 0.0, "max_tokens": 64},
            timeout=5.0,
        )
        p = Policy(CLICK_PROFILE, backend=vc, output=d.name, settle_seconds=0.02)
        self.addCleanup(p.close)
        p.reset("Lift once")
        self.assertTrue(p.connected.wait(1.0))
        time.sleep(0.03)
        p.submit(1, img("top"))
        a = until(p.poll, t=3.0)
        self.assertEqual(a.name, "lift")
        self.assertEqual(p.epoch, 1)
        st = vc.stats()
        self.assertEqual(st["calls"], 2)
        self.assertEqual(st["parse_errors"], 1)
        self.assertEqual(st["errors"], 0)
        self.assertEqual(st["total_tokens"], 240)
        self.assertIn("Valid 1280x720 click targets:", seen[0]["messages"][0]["content"][0]["text"])

    def test_vision_chat_direct_mode_strips_think_and_fences(self):
        replies = [
            '<think>Lower by 10mm</think>\n```json\n{"action":"move_z","mm":-10}\n```',
        ]
        seen = []

        class Mock(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                seen.append(body)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(
                    json.dumps(
                        {
                            "choices": [{"message": {"content": replies[0]}}],
                            "usage": {"prompt_tokens": 80, "completion_tokens": 15, "total_tokens": 95},
                        }
                    ).encode()
                )

        s = ThreadingHTTPServer(("127.0.0.1", 0), Mock)
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        threading.Thread(target=s.serve_forever, daemon=True).start()

        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        vc = VisionChat(f"http://127.0.0.1:{s.server_port}/v1", "mock-vlm", "", timeout=5.0)
        p = Policy(DIRECT_PROFILE, backend=vc, output=d.name, settle_seconds=0.02)
        self.addCleanup(p.close)
        p.reset("Move down")
        self.assertTrue(p.connected.wait(1.0))
        time.sleep(0.03)
        p.submit(1, img("head"))
        a = until(p.poll, t=3.0)
        self.assertEqual(a.name, "move_z")
        self.assertEqual(a.mm, -10)
        self.assertNotIn("click", seen[0]["messages"][0]["content"][0]["text"].lower())

    def test_serve_hardening(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        vc = VisionChat("http://127.0.0.1:9/v1", "unused", "")
        p = Policy(replace(CLICK_PROFILE, max_age=30.0, inference_timeout=30.0), backend=vc, output=d.name)
        self.addCleanup(p.close)
        p.reset("Hold")
        self.assertTrue(p.connected.wait(1.0))
        token = "a" * 32
        s = serve(p, token)
        self.assertTrue(s.daemon_threads)
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        threading.Thread(target=s.serve_forever, daemon=True).start()

        c = http.client.HTTPConnection(*s.server_address, timeout=2)
        try:
            c.request("POST", "/v1/status", "[1, 2, 3]", {"Authorization": "Bearer " + token})
            self.assertEqual(c.getresponse().status, 400)
        finally:
            c.close()



    def test_vision_chat_timeout_validation(self):
        vc = VisionChat("http://127.0.0.1:9/v1", "unused", "", timeout=42.5)
        self.assertEqual(vc.timeout, 42.5)
        for bad in (0, -5, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                VisionChat("http://127.0.0.1:9/v1", "unused", "", timeout=bad)

    def test_done_completion_on_expired_lease_still_stops(self):
        from rua import VisionCallback

        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        cb = VisionCallback(lambda task, text, im: {"action": "done"})
        p = Policy(
            replace(DIRECT_PROFILE, max_age=2.0, action_timeout=5.0, inference_timeout=0.5),
            backend=cb,
            output=d.name,
            settle_seconds=0.01,
        )
        self.addCleanup(p.close)
        p.reset("Finish")
        self.assertTrue(p.connected.wait(1.0))
        time.sleep(0.02)
        p.submit(1, img("head"))
        a = until(p.poll, t=2.0)
        self.assertEqual(a.name, "done")
        with p.lock:
            p.latest = replace(p.latest, captured=time.monotonic() - 5.0)
        self.assertTrue(p.feedback(a.id, "completed", "finished"))
        self.assertTrue(p.revoked)
        self.assertTrue(p.stop_event.is_set())


if __name__ == "__main__":
    unittest.main()