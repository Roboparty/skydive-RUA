# SPDX-FileCopyrightText: 2026 RoboParty
# SPDX-License-Identifier: GPL-3.0-only

import argparse
import os
import sys

from .runtime import VERSION, encoder, inspect_runtime, install


def main():
    parser = argparse.ArgumentParser(prog="rua")
    subs = parser.add_subparsers(dest="command", required=True)
    setup = subs.add_parser("setup", help="install the RUA media service")
    setup.add_argument("--file", help="previously downloaded ruad binary")
    subs.add_parser("doctor", help="verify the client and camera bridge offline")
    subs.add_parser("serve", help="run the loopback robot service")
    for name in ("skydive", "vision", "local"):
        subs.add_parser(name, help=f"run the MuJoCo task with {name}")
    try:
        if sys.argv[1:2] == ["serve"]:
            from .serve import main as start

            return start(sys.argv[2:])
        if sys.argv[1:2] in (["skydive"], ["vision"], ["local"]):
            from examples.pads import cli

            return cli([*sys.argv[2:], "--provider", sys.argv[1]])
        args = parser.parse_args()
        if args.command == "setup":
            print(f"Installing RoboParty ruad v{VERSION}")
            install(args.file)
        loc = inspect_runtime()
        import subprocess

        kwargs = dict(
            capture_output=True,
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            if os.getenv("RUA_DIRECT_H264") in ("1", "early"):
                from .screen import ScreenEncoder

                ScreenEncoder()
                probe = subprocess.run([str(loc), "video-formats"], check=True, **kwargs)
                if b"h264" not in probe.stdout.split():
                    raise RuntimeError("Worker lacks direct H.264 support")
            else:
                codecs = subprocess.run(
                    [encoder(), "-hide_banner", "-encoders"], check=True, **kwargs
                ).stdout
                if b"libx264 " not in codecs:
                    raise RuntimeError("FFmpeg must include libx264")
            version = (
                subprocess.run([str(loc), "version"], check=True, **kwargs)
                .stdout.decode()
                .strip()
            )
            if version != f"ruad {VERSION}":
                raise RuntimeError("ruad version mismatch")
        except subprocess.SubprocessError:
            raise RuntimeError("Could not start ruad or FFmpeg") from None
        print(f"ruad v{VERSION} RTC worker verified: {loc}")
        print("Login and service availability are checked only during a live run.")
    except (RuntimeError, ValueError, OSError, KeyError, ImportError) as exc:
        parser.exit(1, f"rua: {exc}\n")


if __name__ == "__main__":
    main()
