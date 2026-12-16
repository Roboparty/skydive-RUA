# SPDX-FileCopyrightText: 2026 RoboParty
# SPDX-License-Identifier: GPL-3.0-only
"""Optional one-access-unit encoder for a source-built ruad."""
from fractions import Fraction


class ScreenEncoder:
    fps = 24

    def __init__(self):
        try:
            import av
        except ImportError as exc:
            raise RuntimeError("Install the RUA direct-video extra for PyAV") from exc

        self.av = av
        self.ctx = av.CodecContext.create("libx264", "w")
        self.ctx.width, self.ctx.height = 1280, 720
        self.ctx.pix_fmt = "yuv420p"
        self.ctx.time_base = Fraction(1, self.fps)
        self.ctx.framerate = Fraction(self.fps, 1)
        self.ctx.thread_count = 1
        self.ctx.options = {
            "preset": "veryfast",
            "tune": "zerolatency",
            "profile": "baseline",
            "level": "3.1",
            "crf": "22",
            "x264-params": "aud=1:keyint=24:min-keyint=24:scenecut=0:repeat-headers=1",
        }
        self.ctx.open()
        self.pts = 0
        self.frame = None

    def encode(self, image):
        if image is not None:
            if image.size != (1280, 720):
                raise ValueError("expected a 1280x720 panel")
            self.frame = self.av.VideoFrame.from_image(image).reformat(format="yuv420p")
        if self.frame is None:
            raise ValueError("cannot repeat before first panel")
        self.frame.pts = self.pts
        self.pts += 1
        packets = self.ctx.encode(self.frame)
        if len(packets) != 1:
            raise RuntimeError("expected one H.264 access unit")
        return bytes(packets[0])
