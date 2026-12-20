# SPDX-License-Identifier: GPL-3.0-only
"""Optional 24 kHz mono PCM interface. No devices opened on import."""

import threading
import time
import wave
from collections import deque
from contextlib import contextmanager

import numpy as np


def read_wav(path):
    """Read a bounded local PCM file without passing a URL to a media decoder."""
    with wave.open(path, "rb") as source:
        if (source.getnchannels(), source.getsampwidth(), source.getframerate()) != (
            1,
            2,
            24000,
        ):
            raise ValueError("expected mono 24 kHz 16-bit WAV")
        if not 0 < source.getnframes() <= 30 * 24000:
            raise ValueError("expected up to 30 seconds")
        pcm = source.readframes(source.getnframes())
    return [pcm[i : i + 960].ljust(960, b"\0") for i in range(0, len(pcm), 960)] + [
        bytes(960)
    ] * 25


class Voice:
    """One microphone producer and one output consumer per simulation episode."""

    def __init__(self):
        import av

        self.av = av
        self.playout = deque(maxlen=6)
        self.speaking = threading.Event()
        self.finished = threading.Event()
        self.loud = self.quiet = 0
        self.encoder_session = self.decoder_session = None
        self.generation = 0

    def push(self, policy, pcm):
        """Submit 480 signed little-endian samples. Speech revokes motion locally."""
        if len(pcm) != 960:
            raise ValueError("expected 20 ms of mono PCM16 at 24 kHz")
        samples = np.frombuffer(pcm, dtype="<i2")
        loud = np.mean(np.square(samples, dtype=np.float32)) > 380**2
        self.loud = self.loud + 1 if loud else 0
        self.quiet = 0 if loud else self.quiet + 1
        if not self.speaking.is_set() and self.loud >= 4:
            self.finished.clear()
            self.speaking.set()
            self.generation += 1
            self.playout.clear()
            policy.speech(True)
        elif self.speaking.is_set() and self.quiet >= 18:
            self.speaking.clear()
            policy.speech(False)
            self.finished.set()

        if not policy.connected.is_set() or policy.stop_event.is_set():
            return False
        backend = policy.backend
        session = backend.dead
        if self.encoder_session is not session:
            self.enc = self.av.CodecContext.create("libopus", "w")
            self.enc.sample_rate = 24000
            self.enc.layout = "mono"
            self.enc.format = "s16"
            self.encoder_session = session
        frame = self.av.AudioFrame.from_ndarray(
            samples.reshape(1, -1), format="s16", layout="mono"
        )
        frame.sample_rate = 24000
        (packet,) = self.enc.encode(frame)
        return backend.send_audio(bytes(packet), session=session)

    def receive(self, payload, meta):
        """Pass as audio_output. Drop late packets before touching decoder state."""
        session = meta["session"]
        generation = self.generation
        if self.decoder_session != session:
            if self.decoder_session is not None and session < self.decoder_session:
                return
            self.dec = self.av.CodecContext.create("opus", "r")
            self.resample = self.av.AudioResampler(
                format="s16", layout="mono", rate=24000, frame_size=480
            )
            self.decoder_session = session
            self.last = None
        seq = meta["sequence"]
        if self.last is not None and not 0 < (seq - self.last) % 65536 < 32768:
            return
        self.last = seq
        for frame in self.dec.decode(self.av.Packet(payload)):
            for block in self.resample.resample(frame):
                if not self.speaking.is_set() and generation == self.generation:
                    self.playout.append(
                        (
                            session,
                            generation,
                            meta["received"],
                            block.to_ndarray().tobytes(),
                        )
                    )

    def read(self, backend):
        """Get one playout block, including silence during gaps and interruptions."""
        while self.playout:
            try:
                session, generation, at, data = self.playout.popleft()
            except IndexError:
                break
            if (
                session == backend.start
                and not backend.dead.is_set()
                and not backend.interrupt.is_set()
                and generation == self.generation
                and not self.speaking.is_set()
                and time.monotonic() - at < 0.18
            ):
                return data
        return bytes(960)

    @contextmanager
    def headset(self, policy):
        """Explicitly stream the default microphone and speakers for this context."""
        import sounddevice as sd

        if not policy.backend.audio_enabled or not policy.connected.is_set():
            raise RuntimeError("connect a duplex backend before opening audio devices")
        stop = threading.Event()
        errors = []

        def pump():
            try:
                while not stop.is_set() and not policy.stop_event.is_set():
                    data, _ = stream.read(480)
                    if stop.is_set() or policy.stop_event.is_set():
                        break
                    self.push(policy, bytes(data))
                    stream.write(self.read(policy.backend))
            except Exception as exc:  # noqa: BLE001
                if not stop.is_set():
                    errors.append(exc)
                    policy.stop()

        with sd.RawStream(
            samplerate=24000, blocksize=480, channels=1, dtype="int16"
        ) as stream:
            worker = threading.Thread(target=pump, daemon=True)
            worker.start()
            try:
                yield self
            finally:
                stop.set()
                stream.abort()
                worker.join(1)
                policy.speech(False)
        if errors:
            raise RuntimeError("headset failed") from errors[0]
