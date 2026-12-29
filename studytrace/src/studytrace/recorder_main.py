"""Command-line gaze recorder: ``python -m studytrace.recorder_main --out DIR``.

Runs in its own process (own TittaPy SDK copy) until SIGINT/SIGTERM, then stops, consolidates
``gaze.h5`` and prints the recording summary as JSON. Exit code: 0 complete, 1 interrupted, 2 disk error.
"""

import argparse
import json
import signal
import sys
import threading
from dataclasses import asdict
from pathlib import Path

from .clocks import paired_clock_reads
from .gaze_recorder import GazeDiskError, TittaPyGazeSource, run
from .storage import write_json
from .versions import software_versions

RESTORE_TIMEOUT_S = 30.0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True, type=Path, help="folder for the gaze chunks and gaze.h5")
    ap.add_argument("--address", default=None, help="tracker address (default: first tracker found)")
    ap.add_argument("--flush-interval", type=float, required=True, help="seconds between chunk writes")
    ap.add_argument("--gaze-rate", type=int, default=0, help="sampling rate in Hz (default: the tracker's own)")
    args = ap.parse_args(argv)

    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())

    from . import simulator

    source = (
        simulator.SimulatedGazeSource(
            rate_hz=args.gaze_rate, display_area_mm=simulator.calibrated_area(args.out.parent)
        )
        if simulator.active()
        else TittaPyGazeSource(args.address, rate_hz=args.gaze_rate)
    )
    metadata = {
        "device": source.device_info(),
        "software_versions": software_versions(),
        "clock_start": asdict(paired_clock_reads(source.now_us)),
    }

    def write_clock_end() -> None:
        write_json(args.out / "clock_end.json", asdict(paired_clock_reads(source.now_us)), overwrite=True)

    def restore() -> dict:
        """Put the session's calibration back after an outage (a tracker that lost power forgot it)."""
        from .tracker_calibration import load_session_calibration, run_tool

        saved = load_session_calibration(args.out.parent)
        return run_tool(["ensure", "--blob", str(saved.file)], RESTORE_TIMEOUT_S)

    try:
        summary = run(
            args.out,
            source,
            metadata,
            stop,
            args.flush_interval,
            after_stop=write_clock_end,
            restore=None if simulator.active() else restore,
            clock=lambda: asdict(paired_clock_reads(source.now_us)),
        )
    except GazeDiskError as exc:
        print(json.dumps({"error": str(exc), "summary": asdict(exc.summary)}))
        return 2
    print(json.dumps(asdict(summary)))
    return 0 if summary.status == "complete" else 1


if __name__ == "__main__":
    sys.exit(main())
