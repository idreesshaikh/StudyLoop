"""Import what ActivityWatch recorded during a stopped session into the session's activitywatch/ folder.

ActivityWatch (https://activitywatch.net) runs watchers for the front window, idle time, browser tabs and many editors
(VS Code, JetBrains IDEs, Vim, Neovim, Emacs, Zed and others) and serves what they saved on a local REST API
(https://docs.activitywatch.net/en/latest/api/rest.html). Every bucket's events in the session window are written
as Study Events with a recorder.json, so the timeline, the StudyLoop export and the methods draft read them like any
other recorder. The content policy decides what is kept of window titles, addresses and file paths.

    studytrace activitywatch P01 S01 [--content metadata-only|redacted|full] [--url http://localhost:5600]
"""

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import __version__
from .agent_transcripts import POLICIES, _save, _text
from .ide_plugins import _assignment, _iso
from .recorders import mask_secrets, read_manifest, unix_ms, write_manifest

URL = "http://localhost:5600"  # where the docs' API playground expects the server
SOURCE = "activitywatch"
NAMES = ("app", "status", "language")  # names of things, never what the participant typed or read
_KEY = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,39}")
DEADLINE_S = 30  # for the whole import: a server that trickles its answer must not hold up a stop
_FILES = {"events.jsonl", ".events.jsonl.tmp", "recorder.json"}  # what an import writes; write_json's temp files too
KNOWN = {
    "currentwindow": "Which application was in front",
    "afkstatus": "When ActivityWatch saw the participant as away from or back at the computer",
    "web.tab.current": "Which browser tab was active: its site",
    "app.editor.activity": "Which language was being edited, from the editor's ActivityWatch plugin",
}
KEPT = {
    "metadata-only": "No window titles, web addresses or file paths are kept.",
    "redacted": "Window titles, web addresses and file paths are kept with words and known secrets masked.",
    "full": "Window titles, web addresses and file paths are kept, with the home folder shortened to ~ and known "
    "secrets masked.",
}


def _get(url: str, deadline: float):
    try:
        with urllib.request.urlopen(url, timeout=10) as response:  # noqa: S310 - the researcher's own server
            data = bytearray()
            while chunk := response.read(65536):
                data += chunk
                if time.monotonic() > deadline:
                    raise TimeoutError(f"no complete answer within {DEADLINE_S} s")
        return json.loads(data)
    except urllib.error.HTTPError as error:
        raise ValueError(f"ActivityWatch answered {url} with HTTP {error.code}") from error
    except (urllib.error.URLError, OSError) as error:
        raise ValueError(f"ActivityWatch did not answer at {url} ({error}). Is it running?") from error
    except (ValueError, RecursionError) as error:
        raise ValueError(f"ActivityWatch sent something other than JSON from {url}") from error


def fetch(url: str, start_ms: int, end_ms: int) -> tuple[list[tuple[dict, list]], list[str]]:
    """(bucket, events) for every bucket this computer recorded, events between start and end; and the buckets that
    could not be read. A bucket carries the hostname of the device that recorded it: aw-sync and the Android app bring
    other devices' buckets to the same server, and those are not the participant's session."""
    deadline = time.monotonic() + DEADLINE_S
    root = url.rstrip("/") + "/api/0/"
    buckets = _get(root + "buckets/", deadline)
    if not isinstance(buckets, dict):
        raise ValueError("ActivityWatch's bucket list has an unexpected shape")
    try:
        info = _get(root + "info", deadline)
    except ValueError as error:
        raise ValueError(
            f"ActivityWatch hostname could not be verified ({error}); refusing to import buckets from an unverified host"
        ) from error
    if not isinstance(info, dict) or not isinstance(info.get("hostname"), str) or not info["hostname"].strip():
        raise ValueError(
            "ActivityWatch host information has no hostname; refusing to import buckets from an unverified host"
        )
    host = info["hostname"]
    query = urllib.parse.urlencode({"start": _iso(start_ms), "end": _iso(end_ms), "limit": -1})
    found, failed = [], []
    for name, bucket in sorted(buckets.items()):
        if not isinstance(bucket, dict) or host and bucket.get("hostname") not in (host, "unknown", None):
            continue
        try:
            events = _get(f"{root}buckets/{urllib.parse.quote(name, safe='')}/events?{query}", deadline)
        except ValueError as error:
            failed.append(f"bucket {_clean(name)[:80]} could not be read ({error})")
            continue
        if isinstance(events, list):
            found.append((bucket, events))
    return found, failed


def _type(bucket_type: str) -> str:
    name = re.sub(r"[^a-z0-9_]+", "_", str(bucket_type).lower()).strip("_")
    name = re.sub(r"^[^a-z]+", "", name)[:64]
    return name or "activity"


def _clean(text: str) -> str:
    """Text that can be written as UTF-8: a lone surrogate, which JSON allows, becomes '?'."""
    return text.encode("utf-8", "replace").decode("utf-8")


def _home(text: str) -> str:
    """The text with the home folder shortened to ~ wherever it appears: in a path, a file:// address or a title."""
    home = str(Path.home())
    return re.sub(re.escape(home) + r"(?![\w.-])", "~", text) if len(home) > 1 else text


def _payload(data: dict, content: str) -> dict:
    """The event's data as the content policy allows. Numbers, true/false and names of things are always kept."""
    data = dict(data)
    project, file = data.get("project"), data.get("file")
    root = project.rstrip("/") if isinstance(project, str) else ""
    if root and isinstance(file, str) and file.startswith(root + "/"):
        data["file"] = file[len(root) + 1 :]
    payload = {}
    for key, value in data.items():
        if not _KEY.fullmatch(str(key)):
            continue
        if type(value) is bool or (type(value) in (int, float) and abs(value) < 2**53):
            payload[key] = value
        elif not isinstance(value, str) or not value:
            continue
        elif key in NAMES:
            payload[key] = mask_secrets(_home(_clean(value[:200])))
        elif key == "url":
            host = urllib.parse.urlsplit(value).hostname  # ValueError for an address it cannot read
            if host:
                payload["site"] = _clean(host)
            if content != "metadata-only":
                payload["url"] = _text(_home(_clean(value[:2000])), content)
        elif content != "metadata-only":
            payload[key] = _text(_home(_clean(value[:2000])), content)
    return payload


def rows(found, tags: dict, start_ms: int, end_ms: int, content: str) -> tuple[list, int, list]:
    """Study Events for the session window, oldest first; how many events were unreadable; and the (bucket type,
    watcher) pairs that gave events.

    An event that began before the session or ran past it is cut to the session: it starts at the later start and
    its seconds count only the overlap."""
    kept, bad, used = [], 0, set()
    for bucket, events in found:
        raw, watcher = _clean(str(bucket.get("type", ""))[:60]), _clean(str(bucket.get("client") or "unknown")[:60])
        for event in events:
            try:
                begin, seconds = unix_ms(event["timestamp"]), event.get("duration") or 0
                if (
                    type(seconds) not in (int, float)
                    or not 0 <= seconds < 10**7
                    or not isinstance(event.get("data", {}), dict)
                ):
                    raise ValueError
                first, last = max(begin, start_ms), min(begin + seconds * 1000, end_ms)
                if not (last > first or (seconds == 0 and start_ms <= begin <= end_ms)):
                    continue
                data = _payload(event.get("data") or {}, content)
            except (KeyError, TypeError, ValueError, OverflowError):
                bad += 1
                continue
            payload = {**data, "watcher": watcher}
            payload["seconds"] = round((last - first) / 1000, 3)
            kept.append((first, _type(raw), payload))
            used.add((raw, watcher))
    kept.sort(key=lambda row: (row[0], row[1], row[2]["watcher"]))
    events = [
        {**tags, "v": 6, "source": SOURCE, "ts": _iso(ms), "seq": seq, "type": kind, "payload": payload}
        for seq, (ms, kind, payload) in enumerate(kept)
    ]
    return events, bad, sorted(used)


def manifest(used, content: str) -> dict:
    """The recorder.json for the watchers that gave events: what each records, and what of the text is kept."""
    captures = []
    for kind, watcher in used:
        line = KNOWN.get(kind, f"Events from the {watcher} watcher ({kind})") + ", with times."
        if line not in captures:
            captures.append(line)
    if len(captures) > 11:
        captures = [*captures[:10], f"And {len(captures) - 10} more watcher types."]
    return {
        "contract": 1,
        "recorder": SOURCE,
        "title": "ActivityWatch",
        "version": __version__,
        "captures": [*captures, KEPT[content]],
        "content": content,
        "events": ["events.jsonl"],
    }


def _ours(folder: Path) -> bool:
    """Whether the folder is absent or holds only an earlier import, complete or cut short."""
    if folder.is_symlink():
        return False
    if not folder.exists():
        return True
    if (folder / "recorder.json").is_file():
        try:
            return read_manifest(folder)["title"] == "ActivityWatch"
        except (OSError, ValueError):
            return False
    return all(entry.name in _FILES or entry.name.startswith(".recorder.json.") for entry in folder.iterdir())


def import_session(
    session_dir: Path, url: str = URL, content: str = "metadata-only", stopping: bool = False
) -> tuple[int, list[str], list[str]]:
    """Write activitywatch/ for a stopped session: (events saved, watchers that had events, what could not be read).

    A rerun replaces the folder's previous import. Rebuild the timeline afterwards to show the events on it."""
    if content not in POLICIES:
        raise ValueError(f"content must be one of {', '.join(POLICIES)}")
    session_dir = Path(session_dir)
    meta, tags = _assignment(session_dir, stopping)
    start, end = meta["created_unix_ms"], meta["ended_unix_ms"]
    found, problems = fetch(url, start, end)
    events, bad, used = rows(found, tags, start, end, content)
    if bad:
        problems.append(
            f"{bad} event{'' if bad == 1 else 's'} could not be read and {'was' if bad == 1 else 'were'} left out"
        )
    if not events:
        raise ValueError("; ".join(["ActivityWatch has no events from this session's time", *problems]))
    folder = session_dir / SOURCE
    if not _ours(folder):
        raise ValueError(f"{folder} exists and was not written by this import: move it first")
    text = "".join(json.dumps(event, ensure_ascii=False) + "\n" for event in events)
    folder.mkdir(mode=0o700, exist_ok=True)
    _save(folder, "events.jsonl", text)
    write_manifest(folder, manifest(used, content))
    return len(events), sorted({watcher for _, watcher in used}), problems
