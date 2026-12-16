# SPDX-FileCopyrightText: 2026 RoboParty
# SPDX-License-Identifier: GPL-3.0-only
"""Install a pinned RUA media service. The simulator never opens an OS device."""

import hashlib
import os
import platform
import shutil
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

VERSION = "0.3.0"
BASE = f"https://github.com/Roboparty/skydive-RUA/releases/download/v{VERSION}/"
BUILDS = {
    "win32": (
        "ruad-windows-amd64.exe",
        "cb16caf56f921b739a38c2e5dc8258fb99c69e7c14f2c06d1f6a22db74a2595d",
    ),
    "linux": (
        "ruad-linux-amd64",
        "d4b30d617231011bdceaf2d0a7b356c792f7734ce080a2a0cfe384280b7c2025",
    ),
}


def encoder():
    path = shutil.which("ffmpeg")
    if path:
        return path
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError):
        raise RuntimeError(
            "Install FFmpeg with libx264 or install the live extra."
        ) from None


def release():
    if sys.platform not in BUILDS or platform.machine().lower() not in (
        "amd64",
        "x86_64",
    ):
        raise RuntimeError("Build service/ for your platform and set RUA_DAEMON.")
    return BUILDS[sys.platform]


def folder():
    env = "LOCALAPPDATA" if sys.platform == "win32" else "XDG_CACHE_HOME"
    return (
        Path(os.getenv(env) or Path.home() / ".cache")
        / "RoboParty"
        / "RUA"
        / ("ruad-" + VERSION)
    )


def verify(blob, digest):
    if hashlib.sha256(blob).hexdigest() != digest:
        raise ValueError("ruad checksum mismatch. Refusing to launch.")


def inspect_runtime():
    if os.getenv("RUA_DIRECT_H264") in ("1", "early"):
        if not os.getenv("RUA_DAEMON"):
            raise RuntimeError("Direct H.264 needs RUA_DAEMON set to a source build")
    else:
        encoder()
    if custom := os.environ.get("RUA_DAEMON"):
        path = Path(custom)
        if not path.is_absolute() or not path.is_file():
            raise RuntimeError("Set RUA_DAEMON to an absolute executable path.")
        return path
    name, digest = release()
    path = folder() / name
    if not path.is_file():
        raise RuntimeError("Run rua setup to install ruad.")
    verify(path.read_bytes(), digest)
    return path


def install(file=None):
    name, digest = release()
    if file:
        blob = Path(file).read_bytes()
    else:
        for i in range(4):
            try:
                with urllib.request.urlopen(BASE + name, timeout=50) as response:
                    blob = response.read(24 * 1024 * 1024)
                break
            except OSError:
                if i == 3:
                    raise
                time.sleep(i + 1)
    verify(blob, digest)
    root = folder()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as stage:
        tmp = Path(stage) / name
        tmp.write_bytes(blob)
        tmp.chmod(0o700)
        tmp.replace(root / name)
    return root / name
