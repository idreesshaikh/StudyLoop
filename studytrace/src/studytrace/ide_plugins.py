"""StudyCode's VS Code events (source `studycode`). No editor text, paths or arbitrary payloads on the timeline."""

import json
import re
from datetime import datetime, timezone
from pathlib import Path

from .recorders import unix_ms

TYPES = frozenset(
    {
        "editor_focus",
        "editor_active",
        "cursor",
        "document_change",
        "file_save",
        "visible_range",
        "edit_burst",
        "clipboard_paste",
        "attention",
        "heartbeat",
        # StudyCode records these too, beside a session (`vscode/`) as on its own
        "ai_suggestion",
        "behavior_sensor_error",
    }
)
COUNTS = frozenset(
    {
        "line",
        "column",
        "topLine",
        "bottomLine",
        "totalLines",
        "charCount",
        "lineCount",
        "charsAdded",
        "charsDeleted",
        "durationMs",
        "linesTouched",
        "startLine",
        "endLine",
        "focusMs",
        "cursorMs",
        "hoverMs",
        "msSinceInternalCopy",
    }
)


def _safe(payload):
    clean = {k: v for k, v in payload.items() if k in COUNTS and type(v) is int and v >= 0}
    if payload.get("state") in ("focused", "blurred", "active", "idle"):  # window focus; StudyCode's heartbeat
        clean["state"] = payload["state"]
    for key in ("file", "targetFile"):
        if re.fullmatch(r"doc-[0-9]+", str(payload.get(key))):
            clean[key] = payload[key]
    for key in ("origin", "action", "mode"):  # StudyCode's words for how an edit came and a suggestion went
        if isinstance(payload.get(key), str) and re.fullmatch(r"[a-z-]{1,24}", payload[key]):
            clean[key] = payload[key]
    return clean


def _stamp(event):
    return unix_ms(event["ts"])


def _stream(folder, start, end):
    path = folder / "vscode" / "events.jsonl"
    if not path.is_file():
        return
    if path.is_symlink() or path.parent.is_symlink():
        yield None, "Refusing a linked vscode trace"
        return
    expected = 0
    with path.open("rb") as stream:
        for i, line in enumerate(stream, 1):
            try:
                row = json.loads(line)
                if (
                    row["v"] != 6
                    or row["participantId"] != folder.parent.name
                    or row["sessionId"] != f"{folder.parent.name}-{folder.name}"
                    or row["type"] not in TYPES
                    or type(row["seq"]) is not int
                    or row["seq"] < 0
                ):
                    raise ValueError
                timestamp = _stamp(row)
                detail = _safe(row["payload"])
                if row["seq"] != expected:
                    yield None, f"vscode sequence gap at row {i}"
                expected = row["seq"] + 1
                if start <= timestamp <= end:
                    yield (timestamp, "vscode", row["type"], json.dumps(detail), "wall_clock"), None
                else:
                    yield None, f"vscode row {i} outside session time"
            except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
                yield None, f"Invalid vscode row {i}"


def ide_rows(session: Path, start: float, end: float):
    return (row for row, _ in _stream(session, start, end) if row)


def ide_warnings(session: Path) -> list[str]:
    meta = json.loads((session / "metadata.json").read_text())
    issues, count = [], 0
    for row, error in _stream(session, meta["created_unix_ms"], meta.get("ended_unix_ms", float("inf"))):
        count += row is not None
        if error and len(issues) < 10:
            issues.append(error)
    if not count and (meta.get("vscode_enabled") or (session / "vscode").exists()):
        issues.append("VS Code recorded nothing")
    return issues


def _iso(ms):
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _assignment(folder, stopping=False):
    """(metadata, StudyEvent IDs) of a finished session; ``stopping`` allows the session stop is finishing."""
    meta = json.loads((folder / "metadata.json").read_text())
    if not meta.get("ended_unix_ms") or ((folder / "session.json").exists() and not stopping):
        raise ValueError("Select a finalized session")
    sidecar = folder / "studygaze-study.json"
    plan = json.loads(sidecar.read_text()) if sidecar.exists() else {}
    tags = {
        "participantId": meta["participant"],
        "sessionId": f"{meta['participant']}-{meta['session']}",
        "taskId": plan.get("taskId") or "",
        "condition": plan.get("condition") or "",
    }
    return meta, tags
