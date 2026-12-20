# SPDX-FileCopyrightText: 2026 RoboParty
# SPDX-License-Identifier: GPL-3.0-only
"""Robot-only RUA session controller. No desktop capture or OS input."""

import base64
import math
import queue
import subprocess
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
    session_text_limit = 2048  # conservative budget for optional reconnect history

    def __init__(self, *, use_codex_login=False, audio=False, audio_output=None):
        super().__init__()
        self.worker = inspect_runtime()
        self.use_codex_login = use_codex_login
        if audio_output is not None and not callable(audio_output):
            raise TypeError("audio_output must be callable")
        self.audio_enabled = audio or audio_output is not None
        if self.audio_enabled:
            probe = subprocess.run(
                [str(self.worker), "audio-formats"],
                stdin=subprocess.DEVNULL,
                check=False,
                capture_output=True,
                timeout=5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if probe.returncode or b"opus-20ms" not in probe.stdout.split():
                raise RuntimeError(
                    "Duplex audio requires a new ruad source build. Set RUA_DAEMON."
                )
        self.audio_output = audio_output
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
        self.session_error = None
        dead = self.dead

        def audio_sink(packet, at):
            if not dead.is_set() and dead is self.dead:
                self.receive_audio(packet, at)

        self.peer = Peer(
            self.worker,
            self.dead,
            self.receive,
            self.delivered,
            audio_sink if self.audio_enabled else None,
        )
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
        if self.session_error:
            raise RuntimeError(self.session_error)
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

    def send_audio(self, opus_frame, *, session=None):
        """Send one encoded Opus frame upstream when a session is active.

        This is an explicit media API. RUA never opens a microphone or guesses
        an audio codec. The caller owns capture and encoding, then supplies a
        packet at roughly 20 ms intervals.
        """
        peer = self.peer
        if (
            not self.audio_enabled
            or not peer
            or self.dead.is_set()
            or (session is not None and session is not self.dead)
            or self.interrupt.is_set()
            or not self.opened.is_set()
            or self.blocked
        ):
            return False
        return peer.audio(opus_frame)

    def receive_audio(self, packet, at):
        encoded = packet.get("payload")
        if (
            not isinstance(encoded, str)
            or len(encoded) > 8192
            or packet.get("codec") != "audio/opus"
            or not encoded
            or self.interrupt.is_set()
            or self.dead.is_set()
        ):
            return
        try:
            payload = base64.b64decode(encoded, validate=True)
        except (ValueError, TypeError):
            return
        packet = {
            k: packet[k] for k in ("codec", "timestamp", "sequence") if k in packet
        }
        packet.update(epoch=self.epoch, received=at, session=self.start)
        if self.audio_output:
            try:
                self.audio_output(payload, packet)
            except Exception as exc:  # noqa: BLE001
                self.log("audio_sink_error", kind=type(exc).__name__)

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
            error = event.get("error", {})
            code = str(error.get("code", "unknown"))[:48]
            param = str(error.get("param") or "")[:80]
            self.log("rtc_error", code=code, param=param)
            if not self.opened.is_set() and (
                code == "invalid_value"
                or (
                    code == "invalid_session"
                    and param == "session.input[0].content[0].text"
                )
            ):
                self.session_error = "Skydive rejected session parameter: " + (
                    param or "unknown"
                )
                if param == "session.computer.platform":
                    self.session_error += ". Use a supported Windows or macOS host."
                self.dead.set()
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
