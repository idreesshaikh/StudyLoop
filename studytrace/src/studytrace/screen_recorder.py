"""macOS screen capture supervisor and crash recovery."""

import argparse
import os
import select
import signal
import subprocess
import sys
import time
from pathlib import Path

from . import macos
from .video_chunks import (
    Checkpoints,
    capture_input,
    check_encoder,
    encode_command,
    expected_dimensions,
    finalize_segments,
)

__all__ = ["check_encoder", "expected_dimensions", "finalize_segments", "main"]


def _stop_capture(proc) -> None:
    """Ask screencapture to finalize its movie, then escalate without orphaning it."""
    if proc.poll() is not None:
        return
    try:
        proc.send_signal(signal.SIGINT)
        proc.wait(timeout=10)
        return
    except ProcessLookupError:
        return
    except subprocess.TimeoutExpired:
        pass
    try:
        proc.terminate()
        proc.wait(timeout=3)
    except ProcessLookupError:
        return
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        proc.wait()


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
    with subprocess.Popen(command, stdout=subprocess.PIPE, bufsize=0) as proc:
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
    parser.add_argument("--legacy", action="store_true", help="Use native screencapture without checkpoints")
    args = parser.parse_args()
    if sys.platform != "darwin":
        raise RuntimeError("automatic screen recording requires macOS")
    if args.out.exists():
        raise FileExistsError(f"refusing to overwrite {args.out}")
    if not args.legacy:
        if args.out.name != "screen.mov":
            parser.error("checkpoint recording requires an output named screen.mov")
        check_encoder()
        index, width, height = macos.capture_display(args.display)
        size = expected_dimensions(width, height, args.quality)
        return _record(
            encode_command(capture_input(index), size),
            args.out,
            args.ready,
            args.segment_seconds,
            defer_finalization=args.defer_finalization,
        )
    proc = subprocess.Popen(["/usr/sbin/screencapture", "-v", "-x", "-C", f"-D{args.display}", str(args.out)])
    stop_requested = False

    def stop(_signum, _frame):
        # Never wait in a signal handler: the main thread may already hold the subprocess lock in wait(),
        # and re-entering wait() there deadlocks. Just record the request; the main loop stops the capture.
        nonlocal stop_requested
        stop_requested = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    # Allow macOS time to start capture or report a permission error before the flash.
    time.sleep(3)
    if proc.poll() is not None:
        raise RuntimeError(
            f"screencapture exited during startup ({proc.returncode}); check Screen Recording permission"
        )
    args.ready.write_text(str(proc.pid))
    while proc.poll() is None:
        if stop_requested:
            stop_requested = False
            _stop_capture(proc)  # waits and escalates in the main thread, never in a signal handler
            continue
        try:
            proc.wait(timeout=0.2)
        except subprocess.TimeoutExpired:
            pass
    args.ready.unlink(missing_ok=True)
    return proc.returncode


if __name__ == "__main__":
    sys.exit(main())
