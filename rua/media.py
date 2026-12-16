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

from .runtime import encoder

MAX_PACKET = 16 * 1024 * 1024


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

    def __init__(self, worker, dead, on_packet, on_frame):
        self.dead = dead
        self.on_packet = on_packet
        self.on_frame = on_frame
        self.offer = queue.Queue(1)
        self.commands = queue.Queue(64)
        self.lock = threading.Lock()
        self.latest = None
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
        self.send(dict(kind="start"))
        for fn in (self.read, self.write):
            t = threading.Thread(target=self.run, args=(fn,), daemon=True)
            self.threads.append(t)
            t.start()

    def run(self, fn):
        try:
            fn()
        except (OSError, EOFError, ValueError, KeyError, TypeError, queue.Full):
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

    def video(self, seq, image):
        with self.lock:
            self.latest = (seq, image)
        self.wake.set()

    def write(self):
        while not self.dead.is_set():
            self.wake.wait(0.5)
            self.wake.clear()
            while not self.dead.is_set():
                try:
                    msg = self.commands.get_nowait()
                except queue.Empty:
                    break
                write_packet(self.proc.stdin, msg)
            with self.lock:
                frame, self.latest = self.latest, None
            if frame and not self.dead.is_set():
                write_packet(
                    self.proc.stdin, b"V" + struct.pack(">Q", frame[0]) + frame[1]
                )

    def read(self):
        while not self.dead.is_set():
            raw = self.proc.stdout.readline(MAX_PACKET + 1)
            if not raw or len(raw) > MAX_PACKET:
                return
            msg = json.loads(raw)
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
