# SPDX-FileCopyrightText: 2026 RoboParty
# SPDX-License-Identifier: GPL-3.0-only

"""Authenticated loopback transport for simulators in a different process."""

import argparse
import base64
import hmac
import io
import json
import os
import queue
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from PIL import Image

from . import Control, Policy, Profile, Skydive, VisionChat


def parsed_profile(data):
    fields = {**data}
    for k in ("cameras", "clickable", "z_steps_mm", "target_z_mm"):
        fields[k] = tuple(fields.get(k, ()))
    fields["controls"] = tuple(Control(**item) for item in fields.get("controls", ()))
    return Profile(**fields)


def decode_image(data):
    with Image.open(
        io.BytesIO(base64.b64decode(data, validate=True)), formats=["JPEG", "PNG"]
    ) as im:
        if im.width * im.height > 8294400:
            raise ValueError("too many pixels")
        return im.convert("RGB")


def serve(policy, key, port=0, *, persistent=False):
    if len(key) < 32 or not key.isascii():
        raise ValueError("RUA_TOKEN must have >=32 ASCII characters")

    sequence = threading.Lock()

    def handle(op, req):
        if req["episode"] != policy.run_id:
            raise ValueError("wrong session")
        if op == "reset" and persistent:
            if not policy.stop_event.is_set():
                raise ValueError("stop the previous episode before reset")
            return policy.reset(req["goal"])
        if op == "observe":
            if set(req["images"]) != set(policy.profile.cameras):
                raise ValueError("camera mismatch")
            if type(req["captured"]) not in (float, int):
                raise ValueError("expected host monotonic time")
            return policy.submit(
                req["seq"],
                {k: decode_image(v) for k, v in req["images"].items()},
                req.get("status", ""),
                captured=req["captured"],
            )
        if op == "action":
            a = policy.poll()
            if a is None:
                return None
            reply = a.wire(time.monotonic())
            if a.name == "run" and hasattr(policy.backend, "claim"):
                try:
                    reply["ops"] = policy.backend.claim(a)
                except ValueError:
                    policy.feedback(a.id, "rejected", "missing program")
                    return None
            return reply
        if op == "valid":
            return policy.valid(req["id"])
        if op == "predict":
            return policy.predict_next(req["id"], req["expected"])
        if op == "ack":
            return policy.feedback(
                req["id"],
                req["result"],
                req.get("detail", ""),
                endpoint_ok=req.get("endpoint_ok", False),
            )
        if op == "status":
            with policy.lock:
                return {
                    "phase": policy.phase,
                    "speaking": policy.speaking,
                    "needs_instruction": policy.needs_instruction,
                    "executing": policy.executing.id if policy.executing else None,
                    "predicting": bool(policy.forecast),
                    "buffered": bool(policy.pending and policy.executing),
                    "backend": type(policy.backend).__name__,
                    "connected": policy.connected.is_set(),
                    "actions": policy.actions,
                    "last_receipt": policy.previous,
                    "media_frame": policy.backend.last_encoded,
                    "epoch": policy.epoch,
                    "frame": policy.last_seq,
                    "stopped": policy.stop_event.is_set(),
                }
        if op == "hint":
            policy.hint(req["text"])
            return True
        if op == "steer":
            policy.steer(req["text"])
            return True
        if op in ("stop", "pause", "resume"):
            getattr(policy, op)()
            return True
        raise ValueError("unknown operation")

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(4)

        def log_message(self, *args):
            pass

        def reply(self, status, payload):
            body = json.dumps(payload, allow_nan=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            auth = self.headers.get("Authorization", "")
            if (
                self.headers.get("Origin")
                or not auth.isascii()
                or not hmac.compare_digest(auth, "Bearer " + key)
            ):
                self.reply(403, {"error": "forbidden"})
                # A Windows close with unread POST data can reset the socket
                # before the caller reads the refusal. Drain only small bodies,
                # after the response, without parsing or executing the request.
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if 0 < size <= 8192:
                        self.connection.settimeout(0.1)
                        self.rfile.read(size)
                except (ValueError, OSError):
                    pass
                return
            if not self.path.startswith("/v1/"):
                return self.reply(404, {})
            try:
                n = int(self.headers["Content-Length"])
                if not 0 < n <= 16000000:
                    raise ValueError("payload")
                req = json.loads(self.rfile.read(n))
                if not isinstance(req, dict):
                    raise ValueError("expected JSON object")
                op = self.path[4:]
                if op == "action" and "wait_ms" in req:
                    ms = req["wait_ms"]
                    if type(ms) is not int or not 0 <= ms <= 1000:
                        raise ValueError("wait_ms outside 0..1000")
                    # Keep observation, stop and receipt requests live during the wait.
                    # handle() checks the episode again inside the sequence lock.
                    policy.wait_ready(req["episode"], ms / 1000)
                with sequence:
                    value = handle(op, req)
            except (
                queue.Full,
                KeyError,
                TypeError,
                ValueError,
                AttributeError,
                OSError,
                OverflowError,
                Image.DecompressionBombError,
            ):
                return self.reply(400, {"error": "invalid request or receipt"})
            self.reply(200, {"result": value})

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    return server


def main(argv=None):

    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--use-codex-login",
        action="store_true",
        help="Use your existing Codex login for Skydive only",
    )
    ap.add_argument("profile", type=Path)
    ap.add_argument(
        "--headset",
        action="store_true",
        help="Stream the default microphone to Skydive and play incoming audio for one episode",
    )
    ap.add_argument("--lookahead", action="store_true")
    ap.add_argument(
        "--monitor-seconds",
        type=float,
        help="Recheck moving direct actions against fresh video",
    )
    ap.add_argument(
        "--segments",
        action="store_true",
        help="Use the X5 short program profile and return ops",
    )
    ap.add_argument(
        "--recover",
        action="store_true",
        help="Replan failed segments on new observations. Requires --segments",
    )
    ap.add_argument("--settle-seconds", type=float, default=0.16)
    ap.add_argument("--goal", required=True)
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--provider", choices=["vision", "skydive"], required=True)
    ap.add_argument("--vision-timeout", type=float)
    ap.add_argument(
        "--persistent",
        action="store_true",
        help="accept reset after each finished episode",
    )
    args = ap.parse_args(argv)
    if args.recover and not args.segments:
        ap.error("--recover requires --segments")
    if args.segments and str(args.profile) == "x5":
        from examples.composer import profile

        cfg = profile()
    else:
        cfg = parsed_profile(json.loads(args.profile.read_text(encoding="utf-8-sig")))
    backend_type = Skydive
    if args.segments:
        from examples.composer import RecoveryComposer, SegmentComposer, segment_profile

        if args.provider != "skydive":
            ap.error("--segments requires Skydive")
        backend_type = RecoveryComposer if args.recover else SegmentComposer
        cfg = segment_profile(cfg)
    voice = None
    if args.headset:
        if args.provider != "skydive" or args.persistent:
            ap.error("--headset requires a single Skydive episode")
        from .voice import Voice

        voice = Voice()
    with (
        Policy(
            cfg,
            backend_type(
                use_codex_login=args.use_codex_login,
                audio_output=voice.receive if voice else None,
            )
            if args.provider == "skydive"
            else VisionChat(timeout=args.vision_timeout),
            lookahead=args.lookahead,
            monitor_seconds=args.monitor_seconds,
            settle_seconds=args.settle_seconds,
        ) as pi,
        serve(
            pi, os.environ["RUA_TOKEN"], args.port, persistent=args.persistent
        ) as server,
    ):
        run = pi.reset(args.goal)
        print(
            json.dumps(
                {
                    "port": server.server_port,
                    "episode": run,
                    "host_monotonic": time.monotonic(),
                }
            ),
            flush=True,
        )
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            if voice:
                while not pi.connected.wait(0.1):
                    if pi.stop_event.is_set():
                        return
                with voice.headset(pi):
                    pi.stop_event.wait()
            elif args.persistent:
                while t.is_alive():
                    t.join(1)
            else:
                pi.stop_event.wait()
        except KeyboardInterrupt:
            pi.stop()
        finally:
            server.shutdown()
            t.join()


if __name__ == "__main__":
    main()
