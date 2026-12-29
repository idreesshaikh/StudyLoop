"""OpenTelemetry log records from an OTLP/HTTP JSON export request.

Claude Code, Codex and Gemini CLI send their events as OTLP log records. Only the JSON encoding is read
(https://opentelemetry.io/docs/specs/otlp/#json-protobuf-encoding): it needs no dependency, and each agent can be set
to send it. A record becomes a Record with its attributes as plain Python values.
"""

from __future__ import annotations

import base64
import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

MAX_DEPTH = 8  # nested arrays and maps in one attribute value
_NAME = re.compile(r"[A-Za-z0-9_.]{1,128}")  # an event name, not a sentence such as "User prompt. Length: 12."


@dataclass
class Record:
    """One log record: the event name, when it happened (ms since 1970) and its attributes."""

    name: str
    unix_ms: int | None
    attrs: dict = field(default_factory=dict)
    resource: dict = field(default_factory=dict)


def value(any_value, depth: int = 0):
    """An OTLP AnyValue as a Python value, or None when it is malformed. int64 values arrive as strings in JSON;
    they become ints."""
    if not isinstance(any_value, dict) or depth > MAX_DEPTH:
        return None
    if "stringValue" in any_value:
        return any_value["stringValue"] if isinstance(any_value["stringValue"], str) else None
    if "boolValue" in any_value:
        return any_value["boolValue"] if isinstance(any_value["boolValue"], bool) else None
    if "intValue" in any_value:
        return _int(any_value["intValue"])
    if "doubleValue" in any_value:
        number = any_value["doubleValue"]
        if isinstance(number, bool) or not isinstance(number, (int, float)):  # NaN and Infinity are strings in JSON
            return None
        try:
            number = float(number)
        except OverflowError:  # an integer too large for a float
            return None
        return number if math.isfinite(number) else None
    if "arrayValue" in any_value:
        items = _list(any_value["arrayValue"], "values")
        return [value(v, depth + 1) for v in items if isinstance(v, dict)]
    if "kvlistValue" in any_value:
        return attributes(_list(any_value["kvlistValue"], "values"), depth + 1)
    if "bytesValue" in any_value:
        try:
            return base64.b64decode(any_value["bytesValue"], validate=True)
        except (TypeError, ValueError):
            return None
    return None


def _int(raw) -> int | None:
    """A whole number from an int64 field: an int, or a string of digits. 1e400 parses as an infinite float in
    standard JSON, and a 5,000-digit string is past Python's limit; both are None."""
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if -(2**63) <= raw < 2**64 else None
    if isinstance(raw, float):
        return _int(int(raw)) if math.isfinite(raw) and raw.is_integer() else None
    if isinstance(raw, str) and 0 < len(raw) <= 20:
        try:
            return int(raw)
        except ValueError:
            return None
    return None


def _list(holder, name: str) -> list:
    """holder[name] when holder is an object and that is a list, else an empty list."""
    items = holder.get(name) if isinstance(holder, dict) else None
    return items if isinstance(items, list) else []


def attributes(items, depth: int = 0) -> dict:
    out = {}
    if not isinstance(items, list):
        return out
    for item in items:
        if isinstance(item, dict) and isinstance(item.get("key"), str):
            out[item["key"]] = value(item.get("value"), depth)
    return out


def iso_ms(stamp) -> int | None:
    """Milliseconds since 1970 from an ISO 8601 time with a zone, or None."""
    if not isinstance(stamp, str) or not stamp or len(stamp) > 64:
        return None
    try:
        moment = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        if moment.tzinfo is None:
            return None
        return round(moment.timestamp() * 1000)
    except (ValueError, OverflowError):
        return None


def _nanos_ms(nanos) -> int | None:
    number = _int(nanos)
    return number // 1_000_000 if number is not None and number > 0 else None


def records(body) -> list[Record]:
    """Every log record in an ExportLogsServiceRequest. Malformed parts are skipped, never raised, so one bad record
    does not cost the others in its batch."""
    out: list[Record] = []
    if not isinstance(body, dict):
        return out
    for resource_logs in _list(body, "resourceLogs"):
        if not isinstance(resource_logs, dict):
            continue
        resource = resource_logs.get("resource")
        resource = attributes(resource.get("attributes")) if isinstance(resource, dict) else {}
        for scope_logs in _list(resource_logs, "scopeLogs"):
            for record in _list(scope_logs, "logRecords"):
                if isinstance(record, dict) and (found := _record(record, resource)) is not None:
                    out.append(found)
    return out


def _record(record: dict, resource: dict) -> Record | None:
    attrs = attributes(record.get("attributes"))
    body_value = value(record.get("body"))
    # Claude Code names the event in the body (claude_code.user_prompt) and leaves the prefix off event.name; Gemini
    # CLI writes a sentence in the body and the full name in event.name; Codex sends no body and a full event.name,
    # and fills eventName with a source location.
    if not (isinstance(body_value, str) and _NAME.fullmatch(body_value)):
        body_value = None
    candidates = (body_value, attrs.get("event.name"), record.get("eventName"))
    name = next((c for c in candidates if isinstance(c, str) and c), None)
    if name is None:
        return None
    # Claude Code and Gemini CLI set the record time; Codex leaves it 0 and puts the time in an attribute.
    stamp = (
        iso_ms(attrs.get("event.timestamp"))
        or _nanos_ms(record.get("timeUnixNano"))
        or _nanos_ms(record.get("observedTimeUnixNano"))
    )
    return Record(name, stamp, attrs, resource)


def now_ms() -> int:
    return round(datetime.now(timezone.utc).timestamp() * 1000)
