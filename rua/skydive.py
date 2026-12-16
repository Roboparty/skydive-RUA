# SPDX-FileCopyrightText: 2026 RoboParty
# SPDX-License-Identifier: GPL-3.0-only
"""Robot-only RUA session controller. No desktop capture or OS input."""

import math
import queue
import threading
import time
import uuid

from .media import Peer
from .providers import Backend, Click, Command, jpeg
from .runtime import inspect_runtime
from .signaling import signal


def coordinate(value, previous, limit):
    if isinstance(value, dict):
        if "relative" in value:
            delta = value["relative"]
            if type(delta) not in (int, float):
                raise ValueError
            value = previous + delta
        elif "absolute" in value:
            value = value["absolute"]
        else:
            raise ValueError("invalid axis")
    if value is None:
        value = previous
    if (
        type(value) not in (int, float)
        or not math.isfinite(value)
        or not 0 <= value < limit
    ):
        raise ValueError("invalid pointer")
    return min(round(value), limit - 1)


class Skydive(Backend):
    streaming = True

    def __init__(self, *, use_codex_login=False):
        super().__init__()
        self.worker = inspect_runtime()
        self.use_codex_login = use_codex_login
        self.peer = None

    def connect(self, task, epoch, log):
        self.close()
        super().connect(task, epoch, log)
        self.start = time.monotonic()
        self.opened = threading.Event()
        self.last_encoded = -1
        self.sent_at = 0
        self.seen = set()
        self.pointer = (640, 360)
        self.ticket = None
        self.phase = "CONNECTING"
        self.blocked = False
        self.peer = Peer(self.worker, self.dead, self.receive, self.delivered)
        deadline = self.start + 32
        while (
            not self.dead.is_set()
            and not self.interrupt.is_set()
            and time.monotonic() < deadline
        ):
            try:
                sdp = self.peer.offer.get(timeout=0.1)
            except queue.Empty:
                continue
            answer = signal(sdp, task, self.use_codex_login, direct=self.direct)
            self.peer.send({"kind": "answer", "sdp": answer})
            while (
                not self.dead.is_set()
                and not self.interrupt.is_set()
                and time.monotonic() < deadline
            ):
                if self.opened.wait(0.1):
                    return
            break
        raise ConnectionError("RTC session did not open")

    def delivered(self, frame):
        self.sent_at = time.monotonic()
        self.last_encoded = frame
        self.log("bridge_frame", epoch=self.epoch, frame=frame)

    def present(self, frame, im, phase):
        self.phase = phase
        if phase != "READY":
            self.ticket = None
        self.peer.video(frame, im.copy() if self.peer.inline else jpeg(im))

    def event(self, kind, **kw):
        self.peer.send(
            {
                "kind": "dc_send",
                "event": dict(type=kind, event_id="evt_" + uuid.uuid4().hex, **kw),
            }
        )

    def ask(self, ticket, text, im):
        if ticket >= 0:
            self.ticket = ticket
        self.event(
            "input.text.append",
            text=text,
            source="typed",
            submission_id=str(uuid.uuid4()),
        )

    def command(self, cmd, at):
        kind = cmd.get("type")
        if kind in ("computer.wait", "computer.sleep", "computer.release"):
            return True
        if self.direct:
            if self.blocked or at - self.sent_at > 1.0 or kind != "computer.text":
                self.log("ignored_command", kind=kind)
                return False
            payload = cmd.get("text")
            if not isinstance(payload, str) or len(payload) > 512:
                return False
            if self.phase == "MOVING":
                if "".join(payload.split()) != '{"action":"cancel"}':
                    return False
            elif self.phase != "READY" or self.ticket is None:
                return False
            self.post(Command(self.epoch, at, payload, self.ticket))
            self.ticket = None
            return True
        if (
            kind not in ("computer.move", "computer.click")
            or self.blocked
            or at - self.sent_at > 1.0
        ):
            return False
        try:
            x = coordinate(cmd.get("x"), self.pointer[0], 1280)
            y = coordinate(cmd.get("y"), self.pointer[1], 720)
        except (ValueError, OverflowError):
            return False
        self.pointer = (x, y)
        if kind == "computer.move":
            return True
        if self.phase == "MOVING":
            if not (970 <= x < 1263 and 616 <= y < 677):
                return False
        elif self.phase != "READY" or self.ticket is None:
            return False
        self.post(Click(self.epoch, at, x, y, self.ticket))
        self.ticket = None
        return True

    def receive(self, event, at):
        kind = event["type"]
        if kind == "session.closed":
            self.log("session_closed", reason=str(event.get("reason", "unknown"))[:50])
        if kind == "error":
            self.log(
                "rtc_error",
                code=str(event.get("error", {}).get("code", "unknown"))[:48],
            )
        if kind == "peer.rtt":
            self.log("peer_rtt", ms=event["ms"])
        if kind == "peer.state":
            self.log("rtc_state", state=event["state"])
        if kind == "peer.fatal":
            self.log("rtc_failure", reason=event["reason"][:80])
        if kind == "session.created":
            self.opened.set()
        elif kind == "session.closed":
            self.dead.set()
        elif kind == "input.accepted":
            self.log("text_accepted", epoch=self.epoch)
        elif kind == "computer.safety.started":
            self.blocked = True
        elif kind == "computer.safety.finished":
            self.blocked = event.get("outcome") == "blocked"
            if self.blocked:
                self.interrupt.set()
        elif (
            kind == "computer.commands"
            and self.opened.is_set()
            and not self.interrupt.is_set()
        ):
            results = []
            for u in event["updates"]:
                if u["op"] != "ready" or u["command_id"] in self.seen:
                    continue
                self.seen.add(u["command_id"])
                cmd = u["command"]
                stop = cmd["type"] in ("computer.stop", "computer.hangup")
                ok = stop or self.command(cmd, at)
                if stop:
                    self.interrupt.set()
                result = dict(
                    command_id=u["command_id"],
                    timestamp=int((time.monotonic() - self.start) * 1e6),
                    status="succeeded" if ok else "failed",
                )
                if not ok:
                    result["code"] = "execution_failed"
                results.append(result)
                if stop:
                    break
            if results:
                self.event(
                    "computer.command.results", results=results, held_modifiers=[]
                )

    def close(self):
        if self.peer:
            self.peer.close()
            self.peer = None
