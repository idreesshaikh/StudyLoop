"""Trusted timeline adapters. Session directories contain data only, never executable plugins.

The folders that predate the recorder contract have their own adapters. Every other recorder folder is read through
its recorder.json (recorders.py), so a new recorder needs no code here.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from .agent_transcripts import agent_warnings, transcript_rows
from .ide_plugins import ide_rows, ide_warnings
from .recorders import recorder_rows, recorder_warnings, reserved


@dataclass(frozen=True)
class Adapter:
    name: str
    streams: tuple[str, ...] | None  # None: named by each folder's recorder.json
    rows: Callable[[Path, float, float], Iterable[tuple]]
    warnings: Callable[[Path], list[str]] | None = None


def _browser(folder, start, end):
    from .timeline import _browser_rows

    return (row for row in _browser_rows(folder / "browser/events.jsonl") if start <= row[0] <= end)


ADAPTERS = (
    Adapter("Chrome", ("browser",), _browser),
    Adapter("VS Code", ("vscode",), ide_rows, ide_warnings),
    Adapter("Coding agents", ("agent",), transcript_rows, agent_warnings),
    Adapter("Recorders", None, recorder_rows, recorder_warnings),
)


def plugin_rows(folder, start, end):
    for adapter in ADAPTERS:
        for row in adapter.rows(folder, start, end):
            known = len(row) == 5 and (not reserved(row[1]) if adapter.streams is None else row[1] in adapter.streams)
            if not known or not start <= row[0] <= end:
                raise ValueError(f"Invalid timeline row from {adapter.name}")
            yield row


def plugin_warnings(folder):
    issues = []
    # Imported lazily: timeline imports plugin_rows above, and this keeps that module dependency one-way at import time.
    from .timeline import timeline_warnings

    # The timeline's own inputs are checked like an adapter: one that cannot be read is one warning, not the end of all.
    checks = [("Timeline inputs", timeline_warnings)] + [(a.name, a.warnings) for a in ADAPTERS if a.warnings]
    for name, check in checks:
        try:
            issues.extend(check(folder))
        except (OSError, ValueError, TypeError, KeyError) as error:
            issues.append(f"{name} verification failed ({error})")
    return issues
