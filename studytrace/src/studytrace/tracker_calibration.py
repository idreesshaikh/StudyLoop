"""The tracker's calibration as something that can be checked: read it, fingerprint it, put it back.

Entering calibration mode (a Titta run, Tobii Eye Tracker Manager) discards the calibration the tracker holds, and nothing
else tells a recording which calibration it was made with. This module is how a session proves it.

It uses ``tobii_research`` only, which can read and apply a calibration at any time (TittaPy only inside calibration mode),
so every call runs in its own short process, ``python -m studytrace.tracker_calibration``: the two Tobii SDKs never share one.
"""

import argparse
import hashlib
import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from .device import find_tracker


class CalibrationMismatch(RuntimeError):
    """The tracker does not hold the calibration it should, and putting it back did not work."""


class CalibrationToolError(RuntimeError):
    """The calibration tool process failed, crashed or did not answer."""


class CalibrationMissing(RuntimeError):
    """The session has no usable record of the calibration it was made with."""


@dataclass(frozen=True)
class SessionCalibration:
    file: Path  # the tracker's calibration as saved right after `studytrace calibrate`
    blob: bytes
    sha256: str
    bytes: int
    accepted: bool  # the researcher's calibration passed the quality limits


def blob_name(result_name: str) -> str:
    """File name of the tracker calibration saved next to a result file (calibration.json, validation_post.json, ...)."""
    return f"{Path(result_name).stem}_tracker_calibration.bin"


def load_session_calibration(session_dir: Path) -> SessionCalibration:
    """The calibration a session was calibrated with, read back and checked against the fingerprint recorded with it."""
    record_file = Path(session_dir) / "calibration.json"
    if not record_file.exists():
        raise CalibrationMissing(
            f"{session_dir} has no calibration.json: run `studytrace calibrate` for this session first"
        )
    record = json.loads(record_file.read_text(encoding="utf-8"))
    saved = record.get("calibration_blob")
    if not saved:
        raise CalibrationMissing(
            f"{record_file} has no saved tracker calibration (it was made before StudyTrace recorded one): recalibrate"
        )
    file = Path(session_dir) / saved["file"]
    if not file.exists():
        raise CalibrationMissing(f"the saved tracker calibration {file} is missing")
    blob = file.read_bytes()
    if fingerprint(blob) != {"sha256": saved["sha256"], "bytes": saved["bytes"]}:
        raise CalibrationMissing(f"the saved tracker calibration {file} does not match its recorded fingerprint")
    return SessionCalibration(file, blob, saved["sha256"], saved["bytes"], bool(record.get("accepted")))


def _read(tracker) -> bytes:
    data = tracker.retrieve_calibration_data()
    return b"" if data is None else bytes(data)


def fingerprint(blob: bytes) -> dict:
    return {"sha256": hashlib.sha256(blob).hexdigest(), "bytes": len(blob)}


def snapshot(tracker, path: Path) -> dict:
    """Save the calibration the tracker holds right now (never over an existing file)."""
    blob = _read(tracker)
    with open(path, "xb") as f:
        f.write(blob)
    return fingerprint(blob)


def check(tracker, sha256: str) -> dict:
    """Read only: does the tracker hold the calibration with this fingerprint?"""
    fp = fingerprint(_read(tracker))
    return {**fp, "matches": fp["sha256"] == sha256}


def ensure(tracker, expected: bytes) -> dict:
    """Make the tracker hold ``expected``: leave it alone if it does, else apply it and read it back."""
    if not expected:
        raise ValueError("the saved calibration is empty: refusing to apply it")
    reapplied = _read(tracker) != expected
    if reapplied:
        tracker.apply_calibration_data(expected)
        if _read(tracker) != expected:
            raise CalibrationMismatch(
                "the saved calibration was applied but did not take effect: the tracker does not hold it"
            )
    return {**fingerprint(expected), "reapplied": reapplied}


def run_tool(args: list, timeout_s: float, *, run=subprocess.run) -> dict:
    """Run one subcommand in its own process (see the module docstring) and return its JSON answer."""
    argv = [sys.executable, "-m", "studytrace.tracker_calibration", *args]
    try:
        done = run(argv, capture_output=True, text=True, timeout=timeout_s)
    except subprocess.TimeoutExpired as exc:
        raise CalibrationToolError(f"the tracker calibration check did not answer within {timeout_s:g} s") from exc
    try:
        answer = json.loads(done.stdout)
    except ValueError:
        answer = None
    if done.returncode != 0:
        detail = (
            answer["error"]
            if isinstance(answer, dict) and "error" in answer
            else done.stderr.strip() or done.stdout.strip()
        )
        raise CalibrationToolError(f"the tracker calibration check failed: {detail}")
    if not isinstance(answer, dict):
        raise CalibrationToolError(f"the tracker calibration check gave no answer: {done.stdout.strip()!r}")
    return answer


def main(argv=None, tracker=None) -> int:
    ap = argparse.ArgumentParser(
        description="Read, check or restore the calibration the eye tracker holds (prints JSON)."
    )
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("ensure", help="make the tracker hold the calibration in --blob").add_argument(
        "--blob", required=True, type=Path
    )
    sub.add_parser("snapshot", help="save the calibration the tracker holds to --out").add_argument(
        "--out", required=True, type=Path
    )
    sub.add_parser("check", help="does the tracker hold the calibration with this fingerprint?").add_argument(
        "--sha256", required=True
    )
    args = ap.parse_args(argv)
    try:
        tracker = tracker or find_tracker()
        if args.command == "ensure":
            result = ensure(tracker, args.blob.read_bytes())
        elif args.command == "snapshot":
            result = snapshot(tracker, args.out)
        else:
            result = check(tracker, args.sha256)
    except Exception as exc:  # this is the process boundary: whatever went wrong is reported as JSON, exit code 1
        print(json.dumps({"error": f"{type(exc).__name__}: {exc}"}))
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
