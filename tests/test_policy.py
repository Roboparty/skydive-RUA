# SPDX-FileCopyrightText: 2026 RoboParty
# SPDX-License-Identifier: GPL-3.0-only

import base64
import http.client
import json
import queue
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from PIL import Image

from rua import Backend, Click, Control, Observation, Plane, Policy, Profile, VisionChat
from rua.panel import board, resolve
from rua.providers import jpeg
from rua.serve import serve

PROFILE = Profile(
    ("top",), (Control("lift", "Lift"),), "test arm", ("top",), patch_threshold=0.16
)


def img(c="white"):
    return {"top": Image.new("RGB", (160, 80), c)}


def until(fn, t=2):
    end = time.monotonic() + t
    while time.monotonic() < end:
        x = fn()
        if x:
            return x
        time.sleep(0.015)
    raise AssertionError("deadline")


class Replay(Backend):
    streaming = True

    def __init__(self):
        super().__init__()
        self.q = queue.Queue()

    def ask(self, ticket, text, im):
        if ticket >= 0:
            self.q.put(ticket)

    def fire(self, ticket, x=475, y=360, epoch=None):
        self.post(Click(epoch or self.epoch, time.monotonic(), x, y, ticket))


class Tests(unittest.TestCase):
    def start(self, backend=None, *, wakeup=None, **opts):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        b = backend or Replay()
        p = Policy(replace(PROFILE, **opts), backend=b, output=d.name, wakeup=wakeup)
        self.addCleanup(p.close)
        p.reset("Lift once")
        self.assertTrue(p.connected.wait(1))
        time.sleep(0.035)
        return p, b

    def action(self, p, b):
        p.submit(1, img())
        ticket = b.q.get(timeout=2)
        b.fire(ticket)
        return until(p.poll)

    def test_wakeup_without_next_camera_frame(self):
        wake = threading.Event()
        p, b = self.start(wakeup=wake)
        p.submit(1, img())
        b.fire(b.q.get(timeout=2))
        self.assertTrue(wake.wait(1))
        wake.clear()
        a = p.poll()
        self.assertEqual(a.frame, 1)
        self.assertIsNone(p.poll())
        p.pause()
        self.assertTrue(wake.is_set())
        self.assertFalse(p.valid(a.id))

    def test_callback_model(self):
        from rua import VisionCallback

        seen = []

        def predict(task, turn, panel):
            seen.append((task, panel.size))
            return 1000, 88

        p, _ = self.start(VisionCallback(predict))
        p.submit(1, img())
        self.assertEqual(until(p.poll).name, "lift")
        self.assertEqual(seen, [(p._prompt(), (1280, 720))])

    def test_verified_lookahead(self):
        wake = threading.Event()
        p, b = self.start(wakeup=wake)
        p.lookahead = True
        first = self.action(p, b)
        wake.clear()
        self.assertTrue(p.predict_next(first.id, "ending at z=80"))
        self.assertFalse(p.predict_next(first.id, "duplicate"))
        b.fire(b.q.get(timeout=2), 1000, 88)
        until(lambda: p.pending)
        self.assertIsNone(p.poll())
        self.assertFalse(wake.is_set())
        p.feedback(first.id, "completed", endpoint_ok=True)
        self.assertTrue(wake.is_set())
        self.assertEqual(p.poll().name, "lift")

    def test_cancel_buffered_forecast(self):
        p, b = self.start()
        p.lookahead = True
        first = self.action(p, b)
        p.predict_next(first.id, "end at z=80")
        b.fire(b.q.get(timeout=2))
        until(lambda: p.phase == "MOVING" and p.pending)
        b.fire(None, 1050, 640)
        until(lambda: not p.valid(first.id))
        p.feedback(first.id, "completed", endpoint_ok=True)
        self.assertIsNone(p.poll())

    def test_unverified_forecast_is_discarded(self):
        p, b = self.start()
        p.lookahead = True
        first = self.action(p, b)
        p.predict_next(first.id, "end at z=80")
        b.fire(b.q.get(timeout=2))
        until(lambda: p.pending)
        p.feedback(first.id, "completed")
        self.assertIsNone(p.poll())
        self.assertIsNone(p.pending)

    def test_late_forecast_after_failure(self):
        p, b = self.start()
        p.lookahead = True
        first = self.action(p, b)
        p.predict_next(first.id, "end at z=80")
        ticket = b.q.get(timeout=2)
        p.feedback(first.id, "failed", endpoint_ok=True)
        time.sleep(
            0.025
        )  # Windows monotonic clock may still equal the receipt barrier.
        p.submit(2, img())
        fresh = b.q.get(timeout=2)
        b.fire(ticket)
        b.fire(fresh, 1000, 88)
        self.assertEqual(until(p.poll).name, "lift")

    def test_projection(self):
        _, z = board(PROFILE, Observation(1, 1, img()), "READY", 1, "")
        self.assertIsNone(resolve(z, 450, 90))
        self.assertIsNone(resolve(z, 948, 360))
        self.assertEqual(resolve(z, 480, 361), ("point", "top", (80, 40)))
        p = Plane(((1, 0, 0), (0, 1, 0), (0, 0, 1)), (-3, 3, -4, 4))
        self.assertAlmostEqual(p.step((3, 4), (0, 0), 1)[0], 0.6)
        with self.assertRaises(ValueError):
            p.project((3, 5))

    def test_no_duplicate_or_early_ack(self):
        p, b = self.start()
        a = self.action(p, b)
        self.assertTrue(p.valid(a.id))
        self.assertIsNone(p.poll())
        b.fire(1)
        self.assertFalse(p.submit(1, img()))
        with self.assertRaises(ValueError):
            p.feedback("other", "completed")
        old = time.monotonic()
        time.sleep(0.03)
        self.assertTrue(p.feedback(a.id, "completed"))
        self.assertFalse(p.feedback(a.id, "completed"))
        with self.assertRaises(ValueError):
            p.feedback(a.id, "failed")
        self.assertTrue(p.submit(2, img(), captured=old))
        time.sleep(0.26)
        self.assertTrue(b.q.empty())
        p.submit(3, img())
        self.assertEqual(b.q.get(timeout=2), 2)

    def test_pause_stop(self):
        p, b = self.start()
        a = self.action(p, b)
        p.pause()
        p.resume()
        self.assertFalse(p.valid(a.id))
        p.feedback(a.id, "cancelled")
        p.stop()
        self.assertIsNone(p.poll())

    def test_new_panel_required_for_receipt(self):
        p, b = self.start()
        a = self.action(p, b)
        before = time.monotonic()
        p.feedback(a.id, "failed", "miss")
        p.submit(2, img(), captured=before)
        with self.assertRaises(queue.Empty):
            b.q.get(timeout=0.25)
        with patch.object(b, "ask", wraps=b.ask) as sent:
            p.submit(3, img())
            b.q.get(timeout=2)
            pair = json.loads(sent.call_args.args[1].split("Executor feedback: ")[1])
            self.assertEqual(pair["observation"], 3)
            self.assertEqual(pair["receipts"][0]["id"], a.id)
            self.assertEqual(pair["receipts"][0]["result"], "failed")

    def test_pause_outstanding_turn_discards_old_reply(self):
        p, b = self.start()
        p.submit(1, img())
        old = b.q.get(timeout=2)
        p.pause()
        p.speaking = True
        with self.assertRaises(ValueError):
            p.resume()
        p.speaking = False
        p.resume()
        until(lambda: p.connected.is_set() and p.epoch == 2)
        time.sleep(0.04)
        p.submit(2, img())
        new = b.q.get(timeout=2)
        b.fire(old, epoch=1)
        time.sleep(0.06)
        self.assertIsNone(p.poll())
        b.fire(new)
        self.assertEqual(until(p.poll).epoch, 2)

    def test_lost_speech_never_resumes_the_original_task(self):
        p, b = self.start()
        a = self.action(p, b)
        p.speech(True)
        self.assertFalse(p.valid(a.id))
        p.feedback(a.id, "cancelled")
        p.speech(False)
        p.resume()
        b.dead.set()
        until(lambda: p.epoch == 2 and p.connected.is_set())
        self.assertTrue(p.paused and p.needs_instruction)
        with self.assertRaises(ValueError):
            p.resume()
        p.steer("new operator goal")
        p.resume()
        until(lambda: p.epoch == 3 and p.connected.is_set())
        self.assertFalse(p.needs_instruction)

    def test_timeout(self):
        p, b = self.start(action_timeout=0.1)
        a = self.action(p, b)
        time.sleep(0.14)
        self.assertFalse(p.valid(a.id))

    def test_lost_camera(self):
        p, b = self.start(max_age=0.46)
        a = self.action(p, b)
        time.sleep(0.5)
        self.assertFalse(p.valid(a.id))
        p.submit(2, img())
        self.assertFalse(p.valid(a.id))

    def test_expired_stream_requires_new_epoch(self):
        p, b = self.start(max_age=0.6, inference_timeout=5)
        p.submit(1, img())
        old = b.q.get(timeout=2)
        epoch = p.epoch
        time.sleep(0.15)
        p.submit(2, img())
        until(lambda: p.epoch > epoch and p.connected.is_set(), t=1)
        # A frame captured on the same Windows clock tick as reconnect is barred.
        until(lambda: time.monotonic() > p.barrier)
        self.assertTrue(p.submit(3, img()))
        fresh = b.q.get(timeout=2)
        b.fire(old, epoch=epoch)
        b.fire(fresh, 1000, 88)
        self.assertEqual(until(p.poll).name, "lift")

    def test_changed_patch_during_inference(self):
        p, b = self.start()
        p.submit(1, img())
        t = b.q.get(timeout=2)
        p.submit(2, img("black"))
        b.fire(t)
        self.assertEqual(b.q.get(timeout=2), 2)
        self.assertIsNone(p.poll())
        self.assertEqual(p.actions, 0)

    def test_change_before_dispatch(self):
        p, b = self.start()
        p.submit(1, img())
        b.fire(b.q.get(timeout=2))
        until(lambda: p.pending)
        p.submit(2, img("red"))
        self.assertIsNone(p.poll())

    def test_reconnect_and_steer(self):
        p, b = self.start()
        a = self.action(p, b)
        b.dead.set()
        self.assertFalse(p.valid(a.id))
        until(lambda: p.epoch == 2 and p.connected.is_set())
        p.feedback(a.id, "cancelled")
        p.steer("wait for a new goal")
        until(lambda: p.epoch == 3 and p.connected.is_set())
        time.sleep(0.04)
        p.submit(2, img())
        t = b.q.get(timeout=2)
        b.fire(t, epoch=1)
        b.fire(t - 1)
        time.sleep(0.06)
        self.assertIsNone(p.poll())
        b.fire(t)
        a = until(p.poll)
        self.assertEqual(a.epoch, 3)

    def test_model_cancel(self):
        p, b = self.start()
        a = self.action(p, b)
        time.sleep(0.1)
        b.fire(1, 1000, 643)
        until(lambda: not p.valid(a.id))
        self.assertIsNone(p.poll())

    def test_local_http(self):
        p, b = self.start()
        token = "z" * 32
        s = serve(p, token)
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        threading.Thread(target=s.serve_forever, daemon=True).start()

        def call(op, key=token, **kw):
            c = http.client.HTTPConnection(*s.server_address, timeout=2)
            try:
                c.request(
                    "POST",
                    "/v1/" + op,
                    json.dumps(dict(episode=p.run_id, **kw)),
                    {"Authorization": "Bearer " + key},
                )
                r = c.getresponse()
                obj = json.loads(r.read())
                if r.status != 200:
                    return r.status
                return obj["result"]
            finally:
                c.close()

        for _ in range(12):
            self.assertEqual(call("action", "wrong"), 403)
        for bad in (-1, 1001, True, 0.5):
            self.assertEqual(call("action", wait_ms=bad), 400)
        self.assertIsNone(call("action", wait_ms=5))
        result = queue.Queue()
        waiter = threading.Thread(
            target=lambda: result.put(call("action", wait_ms=1000))
        )
        waiter.start()
        self.assertTrue(
            call(
                "observe",
                seq=1,
                captured=time.monotonic(),
                images={"top": base64.b64encode(jpeg(img()["top"])).decode()},
            )
        )
        b.fire(b.q.get(timeout=2))
        a = result.get(timeout=2)
        waiter.join(1)
        self.assertIsNotNone(a)
        self.assertTrue(call("valid", id=a["id"]))
        self.assertFalse(call("predict", id=a["id"], expected="end at 80 mm"))
        p.lookahead = True
        self.assertTrue(call("predict", id=a["id"], expected="end at 80 mm"))
        b.fire(b.q.get(timeout=2), 1000, 88)
        until(lambda: call("status")["buffered"])
        self.assertIsNone(call("action"))
        self.assertTrue(call("ack", id=a["id"], result="completed", endpoint_ok=True))
        self.assertEqual(call("action")["name"], "lift")
        self.assertFalse(call("ack", id=a["id"], result="completed"))
        self.assertEqual(call("ack", id="foreign", result="completed"), 400)

    def test_vision_http_stub(self):
        sent = queue.Queue()

        class Mock(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                sent.put(
                    (
                        self.path,
                        body["model"],
                        body["messages"][0]["content"][1]["image_url"]["url"],
                    )
                )
                self.send_response(200)
                self.end_headers()
                self.wfile.write(
                    json.dumps(
                        {
                            "choices": [
                                {
                                    "message": {
                                        "content": json.dumps({"x": 1001, "y": 90})
                                    }
                                }
                            ]
                        }
                    ).encode()
                )

        s = ThreadingHTTPServer(("127.0.0.1", 0), Mock)
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        p, _b = self.start(
            VisionChat("http://127.0.0.1:" + str(s.server_port) + "/v1", "fake", "")
        )
        p.submit(1, img())
        self.assertEqual(until(p.poll).name, "lift")
        path, model, data = sent.get(timeout=1)
        self.assertEqual((path, model), ("/v1/chat/completions", "fake"))
        self.assertTrue(data.startswith("data:image/jpeg;base64,"))


if __name__ == "__main__":
    unittest.main()
