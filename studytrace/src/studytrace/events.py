"""Append-only recording marker log (one JSON object per line)."""

import json
import os
import time
from pathlib import Path

EVENT_NAMES: frozenset = frozenset(
    {"SYNC_MARKER_START", "SYNC_MARKER_END", "ACCURACY_CHECK_START", "ACCURACY_CHECK_END"}
)


class EventLog:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def log(self, name: str, note: str = "") -> dict:
        if name not in EVENT_NAMES:
            raise ValueError(f"unknown event name {name!r}; allowed: {sorted(EVENT_NAMES)}")
        row = {
            "name": name,
            "unix_ms": time.time_ns() // 1_000_000,
            "mono_ns": time.monotonic_ns(),
            "note": note,
        }
        line = json.dumps(row, ensure_ascii=False)  # newlines inside the note are escaped
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
            f.flush()
            os.fsync(f.fileno())
        return row
