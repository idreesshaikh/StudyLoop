"""Task-outcome harness (FR-INST-16) - correctness ground truth."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from agent_capture.events import (
    EVENT_TASK_OUTCOME,
    SOURCE_HARNESS,
    Keys,
    study_event,
)

Clock = Callable[[], datetime]

_COUNT = {
    kind: re.compile(rf"(\d+) {kind}")
    for kind in ("passed", "failed", "error", "errors", "skipped")
}


def run_pytest(tests_dir: str | Path) -> dict:
    """Run the acceptance suite and return ``{passed, failed, total}``."""
    tests_dir = Path(tests_dir)
    if not tests_dir.exists():
        return {"passed": 0, "failed": 0, "total": 0, "ran": False}
    try:
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                str(tests_dir),
                "-q",
                "--tb=no",
                "-p",
                "no:cacheprovider",
            ],
            capture_output=True,
            text=True,
            timeout=600,
        )
    except (OSError, subprocess.SubprocessError):
        return {"passed": 0, "failed": 0, "total": 0, "ran": False}
    return {**_parse_summary(proc.stdout + proc.stderr), "ran": True}


def _parse_summary(output: str) -> dict:
    counts = {}
    for kind, pat in _COUNT.items():
        m = pat.findall(output)
        counts[kind] = int(m[-1]) if m else 0
    passed = counts["passed"]
    failed = counts["failed"] + counts["error"] + counts["errors"]
    total = passed + failed
    return {"passed": passed, "failed": failed, "total": total}


class Harness:
    """
    Runs the acceptance suite per trigger for one session and tracks the first all-green
    moment for time-to-first-green.
    """

    def __init__(
        self,
        keys: Keys,
        tests_dir: str | Path,
        *,
        clock: Clock | None = None,
        session_start: datetime | None = None,
        state_file: str | Path | None = None,
    ):
        self.keys = keys
        self.tests_dir = Path(tests_dir)
        self.clock = clock or (lambda: datetime.now(UTC))
        # The CLI runs once per trigger. The state file carries the session's
        # start, its next seq and its first green moment from one run to the next.
        self.state_file = Path(state_file) if state_file else None
        state = self._read_state()
        self.session_start = session_start or state.get("start") or self.clock()
        self._seq = state.get("seq", 0)
        self._first_green: datetime | None = state.get("green")

    def _read_state(self) -> dict:
        if self.state_file is None or not self.state_file.is_file():
            return {}
        try:
            raw = json.loads(self.state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if raw.get("sessionId") != self.keys.session_id:
            return {}
        when = {
            key: datetime.fromisoformat(raw[name])
            for key, name in (("start", "sessionStart"), ("green", "firstGreen"))
            if raw.get(name)
        }
        return {**when, "seq": int(raw.get("seq", 0))}

    def _write_state(self) -> None:
        if self.state_file is None:
            return
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        green = self._first_green.isoformat() if self._first_green else None
        state = {
            "sessionId": self.keys.session_id,
            "sessionStart": self.session_start.isoformat(),
            "seq": self._seq,
            "firstGreen": green,
        }
        self.state_file.write_text(json.dumps(state), encoding="utf-8")

    def run(self, trigger: str = "session-end") -> dict:
        """Run the suite and return one ``task_outcome`` StudyEvent."""
        now = self.clock()
        result = run_pytest(self.tests_dir)
        passed_all = result["ran"] and result["total"] > 0 and result["failed"] == 0
        payload = {
            "trigger": trigger,
            "passed": passed_all,
            "failed": result["failed"],
            "total": result["total"],
        }
        if passed_all and self._first_green is None:
            self._first_green = now
        if self._first_green is not None:
            payload["firstGreenMs"] = int(
                (self._first_green - self.session_start).total_seconds() * 1000
            )
        event = study_event(
            self.keys,
            source=SOURCE_HARNESS,
            seq=self._seq,
            type=EVENT_TASK_OUTCOME,
            ts=now.isoformat(timespec="milliseconds"),
            payload=payload,
        )
        self._seq += 1
        self._write_state()
        return event
