"""Supervises the screen recording, and recovers it after a crash."""

import argparse
import os
import select
import signal
import subprocess
import sys
import time
from pathlib import Path

from . import desktop
from .video_chunks import (
    Checkpoints,
    check_encoder,
    encode_command,
    expected_dimensions,
    finalize_segments,
)

__all__ = ["check_encoder", "expected_dimensions", "finalize_segments", "main"]


def _record(command, out: Path, ready: Path, seconds: int, *, defer_finalization=False) -> int:
    writer = Checkpoints(out.parent / "video_chunks", seconds)
    stop_requested = False

    def stop(_signal, _frame):
        nonlocal stop_requested
        stop_requested = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    # Keep draining stdout during shutdown. Waiting before reading could
    # deadlock the encoder on the last fragment. If the supervisor dies,
    # its end of the pipe closes and FFmpeg stops on the next write.
    # On Wayland the encoder reads the pictures from a pipe that it has to inherit.
    with subprocess.Popen(command, stdout=subprocess.PIPE, bufsize=0, close_fds=False) as proc:
        deadline = None
        announced = False
        last_data = time.monotonic()
        try:
            while True:
                now = time.monotonic()
                if stop_requested and deadline is None:
                    proc.send_signal(signal.SIGINT)
                    deadline = now + 10
                if deadline is not None and now > deadline:
                    raise RuntimeError("Screen encoder timed out while stopping")
                if now - last_data > 20:
                    raise RuntimeError("Screen encoder stalled for 20 seconds")
                if not select.select([proc.stdout], [], [], 0.2)[0]:
                    continue
                block = os.read(proc.stdout.fileno(), 1024 * 1024)
                if not block:
                    break
                last_data = time.monotonic()
                writer.feed(block)
                if not announced and writer.count and not stop_requested:
                    ready.write_text(str(proc.pid))
                    announced = True
            code = proc.wait(timeout=5)
            if code not in (0, 255) or not stop_requested:
                raise RuntimeError(f"Screen encoder stopped unexpectedly ({code}). Check logs/screen.log.")
            writer.finish()
        finally:
            ready.unlink(missing_ok=True)
            if proc.poll() is None:
                proc.kill()
    # A session controller assembles the movie after stopping every capture
    # process. A long remux must not consume the recorder shutdown timeout.
    if not defer_finalization:
        finalize_segments(out.parent)
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--display", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--ready", type=Path, required=True)
    parser.add_argument("--quality", choices=("1080p", "720p", "native"), default="1080p")
    parser.add_argument("--segment-seconds", type=int, default=15)
    parser.add_argument("--defer-finalization", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.out.exists():
        raise FileExistsError(f"refusing to overwrite {args.out}")
    if args.out.name != "screen.mov":
        parser.error("checkpoint recording requires an output named screen.mov")
    check_encoder()
    source, width, height = desktop.capture_input(args.display)
    return _record(
        encode_command(source, expected_dimensions(width, height, args.quality)),
        args.out,
        args.ready,
        args.segment_seconds,
        defer_finalization=args.defer_finalization,
    )


if __name__ == "__main__":
    sys.exit(main())
