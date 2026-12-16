# SPDX-FileCopyrightText: 2026 RoboParty
# SPDX-License-Identifier: GPL-3.0-only

"""Backends only see a rendered panel and instruction, never simulator handles."""

import base64
import hashlib
import http.client
import io
import json
import os
import queue
import threading
import time
import urllib.parse
from dataclasses import dataclass


@dataclass(frozen=True)
class Click:
    epoch: int
    at: float
    x: int
    y: int
    ticket: int | None = None


def sha(b):
    return hashlib.sha256(b).hexdigest()


def jpeg(im):
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=92, subsampling=0)
    return buf.getvalue()


class Backend:
    streaming = False

    def __init__(self):
        self.interrupt = threading.Event()
        self.events = queue.Queue(maxsize=32)
        self.dead = threading.Event()
        self.epoch = 0
        self.last_encoded = -1

    def connect(self, task, epoch, log):
        self.events = queue.Queue(maxsize=32)
        self.log = log
        self.epoch = epoch
        self.task = task
        self.dead = threading.Event()

    def post(self, click):
        try:
            self.events.put_nowait(click)
        except queue.Full:
            self.log("input_overflow")

    def present(self, frame, im, phase):
        self.show(frame, im)

    def show(self, frame, im):
        self.last_encoded = frame

    def ask(self, ticket, text, im):
        raise NotImplementedError

    def close(self):
        pass


class VisionChat(Backend):
    """Image+text chat adapter. Remote URLs require HTTPS."""

    def __init__(self, base_url=None, model=None, api_key=None):
        super().__init__()
        self.model = model or os.environ["VISION_MODEL"]
        self.u = u = urllib.parse.urlsplit(base_url or os.environ["VISION_BASE_URL"])
        if u.username or u.password or u.query or u.fragment or not u.hostname:
            raise ValueError("invalid endpoint")
        if u.scheme != "https" and not (
            u.scheme == "http" and u.hostname in ("127.0.0.1", "localhost", "::1")
        ):
            raise ValueError("HTTPS required")
        self.key = os.getenv("VISION_API_KEY", "") if api_key is None else api_key

    def connect(self, task, epoch, log):
        super().connect(task, epoch, log)
        log(
            "api_config",
            model=self.model,
            epoch=epoch,
            host=self.u.hostname,
            sha256=sha(task.encode()),
        )

    def ask(self, ticket, text, im):
        g = self.epoch
        dead = self.dead
        log = self.log
        task = self.task

        def work():
            conn = None
            try:
                ins = (
                    task
                    + "\n"
                    + text
                    + '\nReturn just {"x":123,"y":234}, integer pixel coordinates in this 1280 x 720 panel.'
                )
                data = "data:image/jpeg;base64," + base64.b64encode(jpeg(im)).decode()
                body = json.dumps(
                    {
                        "model": self.model,
                        "messages": [
                            {
                                "role": "user",
                                "content": [
                                    {"type": "text", "text": ins},
                                    {"type": "image_url", "image_url": {"url": data}},
                                ],
                            }
                        ],
                    }
                )
                h = {"Content-Type": "application/json"}
                if self.key:
                    h["Authorization"] = "Bearer " + self.key
                conn = (
                    http.client.HTTPSConnection
                    if self.u.scheme == "https"
                    else http.client.HTTPConnection
                )(self.u.hostname, self.u.port, timeout=15)
                conn.request(
                    "POST", self.u.path.rstrip("/") + "/chat/completions", body, h
                )
                r = conn.getresponse()
                if r.status != 200:
                    raise RuntimeError("request failed")
                answer = json.loads(
                    json.loads(r.read(2097152))["choices"][0]["message"]["content"]
                )
                x, y = answer["x"], answer["y"]
                if (
                    type(x) != int
                    or type(y) != int
                    or not (0 <= x < 1280 and 0 <= y < 720)
                ):
                    raise ValueError("invalid point")
                if not dead.is_set():
                    self.post(Click(g, time.monotonic(), x, y, ticket))
            except Exception as exc:  # noqa: BLE001 - fail closed at the worker boundary
                log("api_error", kind=type(exc).__name__, ticket=ticket, epoch=g)
                dead.set()
            finally:
                if conn:
                    conn.close()

        threading.Thread(target=work, daemon=True).start()

    def close(self):
        self.dead.set()
