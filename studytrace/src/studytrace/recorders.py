"""Recorder folders: <session>/<recorder>/recorder.json plus Study Event files, read without knowing the recorder.

The two schemas in contract/ are copies of the ones StudyLoop publishes (protocol/src/protocol/schema). A recorder
is never code run by StudyTrace: it is a folder that follows the contract. The folders that predate the contract
(browser, agent, vscode) keep their own readers in plugins.py, and may also carry a recorder.json.
"""

import json
import math
import re
from datetime import datetime
from pathlib import Path

from . import __version__
from .storage import write_json

CONTRACT = Path(__file__).with_name("contract")
SCHEMAS = {name: json.loads((CONTRACT / f"{name}.schema.json").read_text()) for name in ("study-event", "recorder")}
# Read by their own adapters. Their manifests describe them; these readers do not read their events.
BUILT_IN = frozenset({"browser", "agent", "vscode"})
# Timeline and StudyLoop stream names, StudyTrace's own folders and the built-in recorders' names: none is a recorder's.
# Kept in step with StudyGaze's reservedName() (src/shared/contract.ts).
RESERVED = BUILT_IN | {
    "studycode",  # the source of StudyCode's events
    "event",
    "foreground",
    "ide",
    "gaze",
    "derived",
    "metrics",
    "logs",
    "raw",
    "studyagent",
    "studybrowser",
}


def reserved(name: str) -> bool:
    """Whether no recorder may take this name: every name starting with studytrace is StudyTrace's own source."""
    return name in RESERVED or name.startswith("studytrace")


MAX_MANIFEST_BYTES = 64_000
MAX_PROBLEMS = 5
_WORD = re.compile(r"[A-Za-z0-9_.:-]{1,40}")
_STAMP = re.compile(r"([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})(?:\.([0-9]+))?(Z|[+-][0-9]{2}:[0-9]{2})")
_SAFE = 2**53 - 1  # the largest whole number JavaScript, and so StudyGaze and StudyLoop's web app, hold exactly
# Secrets removed under every content policy (shared by recorders, agent_transcripts and activitywatch; StudyAgent
# masks the same shapes). Each pattern can start only at its literal prefix or at the start of a run, so masking
# stays linear in the text's length.
SECRET_PATTERNS = (
    (  # also a key cut off before its END line
        re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----(?:[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----|[\s\S]*)"),
        "[redacted private key]",
    ),
    (re.compile(r"\b(?:sk|rk)-[A-Za-z0-9_-]{20,}"), "[redacted secret]"),
    (re.compile(r"\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}"), "[redacted secret]"),
    (
        re.compile(
            r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|glpat-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}"
            r"|npm_[A-Za-z0-9]{30,}|hf_[A-Za-z0-9]{30,})"
        ),
        "[redacted secret]",
    ),
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"), "[redacted secret]"),
    (re.compile(r"\b(?:AIza[0-9A-Za-z_-]{30,}|ya29\.[0-9A-Za-z_-]{20,})"), "[redacted secret]"),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]{16,}=*"), "Bearer [redacted secret]"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*"), "[redacted secret]"),
    (  # Basic only in a header, since "Basic configuration" is English
        re.compile(r"(?i)(\bauthorization[\"']?\s*[:=]\s*[\"']?basic\s+)[A-Za-z0-9+/]{8,}=*"),
        r"\1[redacted secret]",
    ),
    (re.compile(r"(?i)(\baws_secret_access_key\s*[:=]\s*['\"]?)([A-Za-z0-9/+=]{32,})"), r"\1[redacted secret]"),
    (
        re.compile(r"(?<![A-Za-z0-9+.-])([A-Za-z][A-Za-z0-9+.-]*://[^/\s:@]+:)([^/\s@]+)(@)"),
        r"\1[redacted secret]\3",
    ),
)


def mask_secrets(text: str) -> str:
    """Replace known secret shapes while leaving surrounding text intact."""
    for pattern, label in SECRET_PATTERNS:
        text = pattern.sub(label, text)
    return text


_TYPES = {
    "object": "an object",
    "array": "a list",
    "string": "text",
    "integer": "a whole number",
    "number": "a number",
    "boolean": "true or false",
}


def _number(value) -> bool:
    # math.isfinite would overflow on a 400-digit integer.
    return abs(value) <= _SAFE if type(value) is int else type(value) is float and math.isfinite(value)


def unix_ms(stamp) -> int:
    """Milliseconds since 1970 from an RFC 3339 time with a zone and any number of fraction digits; ValueError if it
    is not one. Python 3.10's datetime.fromisoformat reads only 3 or 6 fraction digits."""
    match = _STAMP.fullmatch(stamp) if isinstance(stamp, str) else None
    if not match:
        raise ValueError("not an RFC 3339 time with a zone")
    whole, fraction, zone = match.groups()
    moment = datetime.fromisoformat(whole + ("+00:00" if zone == "Z" else zone))
    return round(moment.timestamp() * 1000 + float("0." + (fraction or "0")) * 1000)


def _event(line: bytes, where: str):
    """(event, None) for a row that follows the Study Event schema, or (None, the problem)."""
    try:
        row = json.loads(line)
        problems = errors(row, SCHEMAS["study-event"], "event")
    except ValueError:
        return None, f"{where} is not JSON"
    except RecursionError:
        return None, f"{where} is nested too deeply"
    return (None, f"{where}: {problems[0]}") if problems else (row, None)


def _is(value, kind: str) -> bool:
    if kind == "integer":
        return _number(value) and float(value).is_integer()
    if kind == "number":
        return _number(value)
    return isinstance(value, {"object": dict, "array": list, "string": str, "boolean": bool}[kind])


def _search(pattern: str, value: str) -> bool:
    # JSON Schema patterns follow JavaScript, where a final $ does not match before a trailing newline.
    return re.search(pattern[:-1] + r"\Z" if pattern.endswith("$") else pattern, value) is not None


def _same(a, b) -> bool:
    return (type(a) is bool) == (type(b) is bool) and a == b


def errors(value, schema: dict, at: str = "value") -> list[str]:
    """Check a value against the part of JSON Schema the contract uses (the StudyLoop tests pin that part)."""
    kind = schema.get("type")
    if kind and not _is(value, kind):
        return [f"{at} must be {_TYPES[kind]}"]
    found = []
    if "const" in schema and not _same(value, schema["const"]):
        found.append(f"{at} must be {json.dumps(schema['const'])}")
    if "enum" in schema and not any(_same(value, option) for option in schema["enum"]):
        found.append(f"{at} must be one of {', '.join(map(str, schema['enum']))}")
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0) or len(value) > schema.get("maxLength", math.inf):
            found.append(f"{at} has the wrong length")
        elif "pattern" in schema and not _search(schema["pattern"], value):
            found.append(f"{at} has the wrong form")
    if _number(value) and not schema.get("minimum", -math.inf) <= value <= schema.get("maximum", math.inf):
        found.append(f"{at} is out of range")
    if isinstance(value, list):
        if not schema.get("minItems", 0) <= len(value) <= schema.get("maxItems", math.inf):
            found.append(f"{at} has the wrong number of items")
        for i, item in enumerate(value):
            found += errors(item, schema.get("items", {}), f"{at}[{i}]")
    if isinstance(value, dict):
        found += [f"{at} needs {key}" for key in schema.get("required", ()) if key not in value]
        if len(value) > schema.get("maxProperties", math.inf):
            found.append(f"{at} has too many entries")
        properties = schema.get("properties", {})
        extra = schema.get("additionalProperties", True)
        for key, item in value.items():
            found += errors(key, schema.get("propertyNames", {}), f"{at} key {key!r}")
            if key in properties:
                found += errors(item, properties[key], f"{at}.{key}")
            elif extra is False:
                found.append(f"{at} has an unknown field {key}")
            elif isinstance(extra, dict):
                found += errors(item, extra, f"{at}.{key}")
    return found


def read_manifest(folder: Path) -> dict:
    """The folder's recorder.json, checked; ValueError says what is wrong."""
    path = folder / "recorder.json"
    if folder.is_symlink() or path.is_symlink() or not path.is_file():
        raise ValueError("recorder.json is missing or linked")
    if path.stat().st_size > MAX_MANIFEST_BYTES:
        raise ValueError("recorder.json is too large")
    try:
        manifest = json.loads(path.read_bytes())
        problems = errors(manifest, SCHEMAS["recorder"], "recorder.json")
    except (UnicodeDecodeError, ValueError) as error:
        raise ValueError("recorder.json is not JSON") from error
    except RecursionError as error:
        raise ValueError("recorder.json is nested too deeply") from error
    if problems:
        raise ValueError("; ".join(problems[:3]))
    if folder.name not in BUILT_IN and folder.name != manifest["recorder"]:
        raise ValueError(f"the folder must be named {manifest['recorder']}")
    if folder.name not in BUILT_IN and reserved(manifest["recorder"]):
        raise ValueError(f"{manifest['recorder']} is a name StudyTrace uses")
    return manifest


def write_manifest(folder: Path, manifest: dict) -> None:
    """Write or replace a manifest StudyTrace itself is responsible for."""
    if problems := errors(manifest, SCHEMAS["recorder"], "recorder.json"):
        raise ValueError("; ".join(problems))
    if folder.is_symlink():
        raise ValueError("Refusing a linked recorder folder")
    write_json(folder / "recorder.json", manifest, overwrite=True)


def found(session: Path) -> list[tuple[Path, dict | None, str | None]]:
    """(folder, manifest, problem) for every folder of the session that has a recorder.json."""
    rows = []
    for folder in sorted(p for p in Path(session).iterdir() if p.is_dir()):
        try:
            if (folder / "recorder.json").exists():
                rows.append((folder, read_manifest(folder), None))
        except PermissionError:
            rows.append((folder, None, "the folder cannot be read"))
        except (OSError, ValueError) as error:
            rows.append((folder, None, str(error)))
    return rows


def plain(payload: dict, content: str) -> dict:
    """The payload fields safe for a timeline or a dataset: numbers and true/false, and from a recorder that keeps
    no text, single words (no spaces, up to 40 characters) such as 'focused' or 'prompt'."""
    keep = {}
    for key, value in payload.items():
        if not _WORD.fullmatch(str(key)):
            continue
        if type(value) is bool or _number(value):
            keep[key] = value
        elif (
            content == "metadata-only"
            and isinstance(value, str)
            and _WORD.fullmatch(value)
            and mask_secrets(value) == value
        ):
            keep[key] = value
    return keep


def events(session: Path, folder: Path, manifest: dict, start: float, end: float):
    """(event, problem) pairs from the folder's Study Event files, checked against the schema and the session.

    A row that fails gives (None, problem). A row after a sequence gap is kept and gives (event, problem).
    A source belongs to one folder, the recorder with the longest name it starts with: help-panel is the help-panel
    folder's even when help writes it. StudyLoop keeps one row per session, source and seq, and drops the rest."""
    participant, name = session.parent.name, session.name
    listed, used_sources = set(), set()
    longer = [other.name for other, _ in readable(session) if other.name.startswith(manifest["recorder"] + "-")]
    for file in manifest.get("events", []):
        if file.casefold() in listed:  # one file on a disk that ignores case, such as APFS
            yield None, f"{folder.name}/{file} is listed twice"
            continue
        listed.add(file.casefold())
        path = folder / file
        if path.is_symlink():
            yield None, f"Refusing a linked {folder.name}/{file}"
            continue
        if not path.exists():
            yield None, f"{folder.name}/{file} is missing"
            continue
        if not path.is_file():
            yield None, f"{folder.name}/{file} is not a regular file"
            continue
        expected, source, seen = 0, None, set()
        with path.open("rb") as rows:
            for i, line in enumerate(rows, 1):
                where = f"{folder.name}/{file} row {i}"
                row, problem = _event(line, where)
                if problem:
                    yield None, problem
                    continue
                own = row.get("source", "")
                if own != manifest["recorder"] and not own.startswith(manifest["recorder"] + "-"):
                    yield None, f"{where}: source must be {manifest['recorder']} or start with {manifest['recorder']}-"
                    continue
                if owner := max((n for n in longer if own == n or own.startswith(n + "-")), key=len, default=None):
                    yield None, f"{where}: source {own} belongs to the {owner} folder"
                    continue
                if source not in (None, own):
                    yield None, f"{where}: one source per file"
                    continue
                if source is None and own in used_sources:
                    yield None, f"{where}: source {own} is already used by another file in {folder.name}"
                    continue
                if row["participantId"] != participant or row["sessionId"] != f"{participant}-{name}":
                    yield None, f"{where} belongs to another session"
                    continue
                try:
                    stamp = unix_ms(row["ts"])
                except (ValueError, OverflowError):
                    yield None, f"{where} has an invalid time"
                    continue
                if row["seq"] in seen:
                    yield None, f"{where}: seq {row['seq']} repeats an earlier row"
                    continue
                seen.add(row["seq"])
                if source is None:
                    used_sources.add(own)
                source = own
                gap = None if row["seq"] == expected else f"{where}: sequence gap"
                expected = row["seq"] + 1
                if not start <= stamp <= end:
                    yield None, f"{where} is outside the session time"
                    continue
                yield {**row, "unix_ms": stamp}, gap


def readable(session: Path):
    """(folder, manifest) for every valid recorder folder these readers handle (not the built-in ones)."""
    for folder, manifest, _ in found(session):
        if manifest and folder.name not in BUILT_IN:
            yield folder, manifest


def recorder_rows(session: Path, start: float, end: float):
    """Timeline rows from every recorder folder that follows the contract."""
    for folder, manifest in readable(session):
        for event, _ in events(session, folder, manifest, start, end):
            if event:
                detail = json.dumps(plain(event["payload"], manifest["content"]))
                yield event["unix_ms"], manifest["recorder"], event["type"], detail, "wall_clock"


def recorder_warnings(session: Path) -> list[str]:
    meta = json.loads((session / "metadata.json").read_text())
    start, end = meta["created_unix_ms"], meta.get("ended_unix_ms", math.inf)
    issues = [f"{folder.name}: {problem}" for folder, _, problem in found(session) if problem]
    for folder, manifest in readable(session):
        problems = [problem for _, problem in events(session, folder, manifest, start, end) if problem]
        issues += problems[:MAX_PROBLEMS]
        if len(problems) > MAX_PROBLEMS:
            issues.append(f"{folder.name}: {len(problems) - MAX_PROBLEMS} more problems")
    for folder in sorted(p for p in session.iterdir() if p.is_dir() and not reserved(p.name)):
        try:
            if not (folder / "recorder.json").exists() and any(folder.glob("*.jsonl")):
                issues.append(f"{folder.name} has events but no recorder.json, so it was not read")
        except PermissionError:
            continue  # found() has said the folder cannot be read
    return issues


def described(session: Path) -> list[dict]:
    """The valid manifests of a session, built-in folders included, for consent and methods text."""
    return [manifest for _, manifest, _ in found(session) if manifest]


def agent_manifest(folder: Path, policy: str) -> dict:
    """The manifest of the agent folder that StudyTrace writes, from what the folder holds."""
    captures = [
        "When the participant prompted a coding agent, when it replied and which tools it ran, with sizes and times."
    ]
    if policy == "redacted":
        captures.append(
            "The conversation with the coding agent, with known secrets masked. Reasoning text is never kept."
        )
    elif policy == "full":
        captures.append("The full conversation with the coding agent. Reasoning text is never kept.")
    if (folder / "raw").is_dir():
        captures.append("A copy of the agent's own log files, as the agent wrote them.")
    manifest = {
        "contract": 1,
        "recorder": "studyagent",
        "title": "StudyTrace",
        "version": __version__,
        "captures": captures,
        "content": policy,
        "events": ["transcripts.jsonl"],
    }
    if (folder / "transcript.md").is_file():
        manifest["files"] = {"transcript.md": "Readable transcript"}
    return manifest
