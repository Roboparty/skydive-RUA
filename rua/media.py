# SPDX-FileCopyrightText: 2026 RoboParty
# SPDX-License-Identifier: GPL-3.0-only
"""In-memory IPC with the ruad WebRTC service."""

import json
import os
import queue
import struct
import subprocess
import threading
import time
from collections import deque

from .runtime import encoder

MAX_PACKET = 16 * 1024 * 1024
MAX_AUDIO_PACKET = 1275


def opus_packet(payload):
    """Encode one already encoded Opus sample for the media worker.

    RUA does not open an operating-system microphone. Callers that have an
    Opus encoder can feed one packet at a time through ``Skydive.send_audio``.
    The worker keeps the media clock at 20 ms per packet.
    """
    if not isinstance(payload, (bytes, bytearray, memoryview)):
        raise TypeError("audio payload must be bytes")
    data = bytes(payload)
    if not 0 < len(data) <= MAX_AUDIO_PACKET:
        raise ValueError("invalid Opus packet length")
    # One 20 ms frame (SILK, hybrid or CELT) per RTP payload.
    config = data[0] >> 3
    if data[0] & 3 or config not in (1, 5, 9, 13, 15, 19, 23, 27, 31):
        raise ValueError("expected a single 20 ms Opus frame")
    return b"A" + data


def write_packet(pipe, value):
    data = (
        value
        if isinstance(value, bytes)
        else json.dumps(value, separators=(",", ":")).encode()
    )
    if not 0 < len(data) <= MAX_PACKET:
        raise ValueError("Invalid media packet length")
    pipe.write(struct.pack(">I", len(data)) + data)
    pipe.flush()


class Peer:
    """Single writer, replaceable video slot, ordered control messages."""

    def __init__(self, worker, dead, on_packet, on_frame, on_audio=None):
        self.dead = dead
        self.on_packet = on_packet
        self.on_frame = on_frame
        self.on_audio = on_audio
        self.offer = queue.Queue(1)
        self.commands = queue.Queue(64)
        self.lock = threading.Lock()
        self.latest = None
        self.audio_queue = deque(maxlen=5)
        self.incoming = queue.Queue(5)
        self.wake = threading.Event()
        self.threads = []
        env = {
            k: v
            for k, v in os.environ.items()
            if k.upper()
            in {
                "SYSTEMROOT",
                "WINDIR",
                "TEMP",
                "TMP",
                "PATH",
                "LANG",
                "SSL_CERT_FILE",
                "LD_LIBRARY_PATH",
            }
        }
        self.inline = os.getenv("RUA_DIRECT_H264") in ("1", "early")
        if self.inline:
            from .screen import ScreenEncoder

            self.codec = ScreenEncoder()
            self.early = os.getenv("RUA_DIRECT_H264") == "early"
        else:
            env["RUA_FFMPEG"] = encoder()
        self.proc = subprocess.Popen(
            [str(worker)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            cwd=worker.parent,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        start = {"kind": "start"}
        if self.inline:
            start["video"] = "h264"
        if on_audio:
            start["audio"] = "opus"
            threading.Thread(target=self.play, daemon=True, name="rua-audio").start()
        self.send(start)
        for fn in (self.read, self.write):
            t = threading.Thread(target=self.run, args=(fn,), daemon=True)
            self.threads.append(t)
            t.start()

    def run(self, fn):
        try:
            fn()
        except (
            OSError,
            EOFError,
            ValueError,
            KeyError,
            TypeError,
            RuntimeError,
            queue.Full,
        ):
            self.on_packet(
                {"type": "peer.fatal", "reason": "invalid media packet or closed pipe"},
                time.monotonic(),
            )
        finally:
            self.dead.set()
            self.wake.set()

    def send(self, message):
        try:
            self.commands.put_nowait(message)
        except queue.Full:
            self.dead.set()
            return
        self.wake.set()

    def audio(self, payload):
        if self.dead.is_set() or not self.on_audio:
            return False
        self.audio_queue.append((time.monotonic(), opus_packet(payload)))
        self.wake.set()
        return True

    def play(self):
        # Never call an application sink from the control channel reader.
        while not self.dead.is_set():
            try:
                msg, at = self.incoming.get(timeout=0.1)
            except queue.Empty:
                continue
            if not self.dead.is_set() and time.monotonic() - at < 0.15:
                self.on_audio(msg, at)

    def video(self, seq, image):
        with self.lock:
            self.latest = (seq, image)
        self.wake.set()

    def write(self):
        seq = None
        due = 0
        while not self.dead.is_set():
            wait = max(0, due - time.perf_counter()) if seq is not None else 0.5
            self.wake.wait(wait)
            self.wake.clear()
            while not self.dead.is_set():
                try:
                    msg = self.commands.get_nowait()
                except queue.Empty:
                    break
                write_packet(self.proc.stdin, msg)
            if self.audio_queue and not self.dead.is_set():
                at, packet = self.audio_queue.popleft()
                if time.monotonic() - at < 0.1:
                    write_packet(self.proc.stdin, packet)
                if self.audio_queue:
                    self.wake.set()
            with self.lock:
                if self.inline:
                    # Only a fresh panel can take a future slot. Repeats stay paced.
                    lead = due - time.perf_counter()
                    if lead > 0 and (
                        not self.early
                        or self.latest is None
                        or lead > 1 / self.codec.fps
                    ):
                        continue
                frame, self.latest = self.latest, None
            if self.inline and (frame or seq is not None):
                if frame:
                    seq = frame[0]
                now = time.perf_counter()
                step = 1 / self.codec.fps
                due = max(due + step, now + step / 2) if due else now + step
                data = self.codec.encode(frame[1] if frame else None)
                write_packet(self.proc.stdin, b"H" + struct.pack(">Q", seq) + data)
            elif frame and not self.dead.is_set():
                write_packet(
                    self.proc.stdin, b"V" + struct.pack(">Q", frame[0]) + frame[1]
                )

    def read(self):
        while not self.dead.is_set():
            raw = self.proc.stdout.readline(MAX_PACKET + 1)
            if not raw or len(raw) > MAX_PACKET:
                return
            msg = json.loads(raw)
            if msg["kind"] == "rtt":
                self.on_packet({"type": "peer.rtt", "ms": msg["ms"]}, time.monotonic())
            if msg["kind"] == "frame":
                self.on_frame(msg["seq"])
            if msg["kind"] == "state":
                self.on_packet(
                    {"type": "peer.state", "state": msg["state"]}, time.monotonic()
                )
            if msg["kind"] == "fatal":
                self.on_packet(
                    {"type": "peer.fatal", "reason": msg["message"]}, time.monotonic()
                )
            if msg["kind"] in ("fatal", "dc_closed"):
                return
            if msg["kind"] == "offer":
                self.offer.put_nowait(msg["sdp"])
            if msg["kind"] == "dc_recv":
                self.on_packet(json.loads(msg["raw"]), time.monotonic())
            if msg["kind"] == "audio" and self.on_audio:
                try:
                    self.incoming.put_nowait((msg, time.monotonic()))
                except queue.Full:
                    pass

    def close(self):
        self.dead.set()
        self.wake.set()
        self.threads[1].join(0.3)
        if self.threads[1].is_alive():
            self.proc.kill()
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        for t in self.threads:
            t.join(1)
        self.proc.stdout.close()
