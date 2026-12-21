# SPDX-FileCopyrightText: 2026 RoboParty
# SPDX-License-Identifier: GPL-3.0-only

"""Backends only see a rendered panel and instruction, never simulator handles."""

import base64
import hashlib
import http.client
import io
import json
import math
import os
import queue
import re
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


@dataclass(frozen=True)
class Command:
    epoch: int
    at: float
    payload: object
    ticket: int | None


def sha(b):
    return hashlib.sha256(b).hexdigest()


def jpeg(im):
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=92, subsampling=0)
    return buf.getvalue()


class Backend:
    streaming = False
    direct = False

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

    def receipt(self, action_id, result, detail):
        """Optional, nonblocking local update for an accepted executor receipt."""

    def close(self):
        pass


class VisionCallback(Backend):
    """Wrap a blocking SDK returning a pixel pair or a direct action object."""

    def __init__(self, predict):
        super().__init__()
        self.predict = predict

    def ask(self, ticket, text, im):
        dead, epoch, task, log = self.dead, self.epoch, self.task, self.log

        def work():
            try:
                result = self.predict(task, text, im.copy())
                if self.direct:
                    if not dead.is_set():
                        self.post(Command(epoch, time.monotonic(), result, ticket))
                    return
                x, y = result
                if (
                    type(x) is not int
                    or type(y) is not int
                    or not (0 <= x < im.width and 0 <= y < im.height)
                ):
                    raise ValueError("invalid point")
                if not dead.is_set():
                    self.post(Click(epoch, time.monotonic(), x, y, ticket))
            except Exception as exc:
                log("api_error", kind=type(exc).__name__, ticket=ticket, epoch=epoch)
                dead.set()

        threading.Thread(target=work, daemon=True).start()

    def close(self):
        self.dead.set()

_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)


def _content_to_text(content):
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text", "")))
            elif isinstance(item, str):
                parts.append(item)
        return "\n".join(parts)
    if isinstance(content, str):
        return content
    raise ValueError("unsupported message content")


def _iter_chunk_dicts(content):
    """Yield (cleaned_text, [(dict_obj, raw_slice), ...]) across fenced blocks then prose."""
    cleaned = _THINK_RE.sub("", _content_to_text(content)).strip()
    candidates = [m.group(1).strip() for m in _FENCE_RE.finditer(cleaned)]
    candidates.append(cleaned)
    decoder = json.JSONDecoder()
    for chunk in candidates:
        found = []
        i, n = 0, len(chunk)
        while i < n:
            idx = chunk.find("{", i)
            if idx < 0:
                break
            try:
                obj, end = decoder.raw_decode(chunk, idx)
            except json.JSONDecodeError:
                i = idx + 1
            else:
                if isinstance(obj, dict):
                    found.append((obj, chunk[idx:end]))
                i = end
        yield cleaned, found


def extract_json_text(content):
    """Strip <think> blocks / markdown fences and extract the last JSON object slice."""
    cleaned = ""
    for cleaned, found in _iter_chunk_dicts(content):
        if found:
            return found[-1][1]
    return cleaned


def parse_click_json(content, width=1280, height=720):
    """Extract integer (x, y) pixel coordinates from a VLM text or content-list reply."""
    found = None
    for _, dicts in _iter_chunk_dicts(content):
        pts = [obj for obj, _ in dicts if "x" in obj and "y" in obj]
        if pts:
            found = pts[-1]
            break
    if found is None:
        raise ValueError("no JSON coordinate object in response")
    raw_x, raw_y = found["x"], found["y"]
    if isinstance(raw_x, bool) or isinstance(raw_y, bool):
        raise ValueError("boolean coordinate")
    if not isinstance(raw_x, (int, float)) or not isinstance(raw_y, (int, float)):
        raise ValueError("non-numeric coordinate")
    if not (math.isfinite(raw_x) and math.isfinite(raw_y)):
        raise ValueError("non-finite coordinate")
    x, y = int(round(raw_x)), int(round(raw_y))
    if not (0 <= x < width and 0 <= y < height):
        raise ValueError("point out of bounds")
    return x, y


class VisionChat(Backend):
    """Image+text chat adapter. Remote URLs require HTTPS."""

    def __init__(
        self,
        base_url=None,
        model=None,
        api_key=None,
        *,
        options=None,
        timeout=None,
    ):
        super().__init__()
        if options is None:
            options = json.loads(os.getenv("VISION_OPTIONS", "{}"))
        if not isinstance(options, dict) or options.keys() & {
            "model",
            "messages",
            "stream",
            "tools",
            "tool_choice",
        }:
            raise ValueError("invalid vision request options")
        self.options = dict(options)
        self.pool = queue.SimpleQueue()
        self.model = model or os.environ["VISION_MODEL"]
        self.u = u = urllib.parse.urlsplit(base_url or os.environ["VISION_BASE_URL"])
        if u.username or u.password or u.query or u.fragment or not u.hostname:
            raise ValueError("invalid endpoint")
        if u.scheme != "https" and not (
            u.scheme == "http" and u.hostname in ("127.0.0.1", "localhost", "::1")
        ):
            raise ValueError("HTTPS required")
        self.key = os.getenv("VISION_API_KEY", "") if api_key is None else api_key
        raw_to = (os.getenv("VISION_TIMEOUT") or "15") if timeout is None else timeout
        self.timeout = float(raw_to)
        if not math.isfinite(self.timeout) or self.timeout <= 0:
            raise ValueError("invalid timeout")
        self._stats_lock = threading.Lock()
        self.calls = 0
        self.errors = 0
        self.parse_errors = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.total_tokens = 0

    def stats(self):
        with self._stats_lock:
            return {
                "calls": self.calls,
                "errors": self.errors,
                "parse_errors": self.parse_errors,
                "prompt_tokens": self.prompt_tokens,
                "completion_tokens": self.completion_tokens,
                "total_tokens": self.total_tokens,
            }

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
        pool = self.pool

        def work():
            conn = None
            try:
                instruction = (
                    "Return only one JSON action object."
                    if self.direct
                    else 'Return only a JSON object with integer fields "x" and "y" in absolute 1280 x 720 panel pixels.'
                )
                ins = f"{task}\n{text}\n{instruction}"
                data = "data:image/jpeg;base64," + base64.b64encode(jpeg(im)).decode()
                body = json.dumps(
                    {
                        **self.options,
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
                try:
                    conn = pool.get_nowait()
                except queue.Empty:
                    factory = (
                        http.client.HTTPSConnection
                        if self.u.scheme == "https"
                        else http.client.HTTPConnection
                    )
                    conn = factory(self.u.hostname, self.u.port, timeout=self.timeout)
                with self._stats_lock:
                    self.calls += 1
                started = time.monotonic()
                conn.request(
                    "POST", self.u.path.rstrip("/") + "/chat/completions", body, h
                )
                r = conn.getresponse()
                if r.status != 200:
                    log("api_status", ticket=ticket, status=r.status)
                    raise RuntimeError("request failed")
                response = json.loads(r.read(2097152))
                log(
                    "api_response",
                    ticket=ticket,
                    model=response.get("model"),
                    elapsed_ms=round(1000 * (time.monotonic() - started), 2),
                    reasoning_tokens=(
                        (response.get("usage") or {}).get("completion_tokens_details")
                        or {}
                    ).get("reasoning_tokens"),
                )
                usage = response.get("usage") or {}
                if isinstance(usage, dict):
                    pt = int(usage.get("prompt_tokens") or 0)
                    ct = int(usage.get("completion_tokens") or 0)
                    tt = int(usage.get("total_tokens") or (pt + ct))
                    with self._stats_lock:
                        self.prompt_tokens += pt
                        self.completion_tokens += ct
                        self.total_tokens += tt
                content = response["choices"][0]["message"].get("content")
                if not dead.is_set() and not r.will_close:
                    pool.put(conn)
                    conn = None
                if self.direct:
                    try:
                        cleaned = extract_json_text(content)
                    except ValueError as pexc:
                        with self._stats_lock:
                            self.parse_errors += 1
                        log("api_parse_error", reason=str(pexc), ticket=ticket, epoch=g)
                        return
                    if not dead.is_set() and not self.interrupt.is_set():
                        self.post(Command(g, time.monotonic(), cleaned, ticket))
                    return
                try:
                    x, y = parse_click_json(content, im.width, im.height)
                except ValueError as pexc:
                    with self._stats_lock:
                        self.parse_errors += 1
                    snippet = " ".join(str(content or "").splitlines())[:120]
                    log(
                        "api_parse_error",
                        reason=str(pexc),
                        snippet=snippet,
                        ticket=ticket,
                        epoch=g,
                    )
                    return
                if not dead.is_set() and not self.interrupt.is_set():
                    self.post(Click(g, time.monotonic(), x, y, ticket))
            except Exception as exc:  # noqa: BLE001 - fail closed at the worker boundary
                with self._stats_lock:
                    self.errors += 1
                log("api_error", kind=type(exc).__name__, ticket=ticket, epoch=g)
                dead.set()
            finally:
                if conn:
                    conn.close()

        threading.Thread(target=work, daemon=True).start()

    def close(self):
        self.dead.set()
        pool, self.pool = self.pool, queue.SimpleQueue()
        while not pool.empty():
            pool.get().close()
