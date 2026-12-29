"""The recorder folder: <session>/studyagent-live/ with recorder.json and events.jsonl (Study Event v6).

A session folder is <participant>/<session>. StudyAgent either makes one (recording alone) or follows one that
StudyTrace or StudyGaze is recording: it starts when session.json says the session is running and stops when the
session ends, as every recorder that follows a host does (StudyGaze docs/framework.md, Decision 6). StudyTrace,
StudyGaze and StudyLoop read the folder through its manifest, without knowing StudyAgent.
"""

from __future__ import annotations

import json
import os
import re
import threading
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from .agents import Event
from .otlp import now_ms

RECORDER = "studyagent-live"
EVENTS = "events.jsonl"
STATE = ".state.json"  # hashed agent session IDs and their numbers; not a study file, so not in the manifest
LOCK = ".lock"  # held while a recorder writes the folder
LAST_MS = 253_402_300_799_999  # the end of year 9999, the last time a Study Event's ts can hold
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")


class FolderError(Exception):
    """A session folder StudyAgent cannot record into, with the reason in words."""


@dataclass
class Target:
    """The session being recorded: where, for whom, under which condition, and from when."""

    session: Path
    participant: str
    name: str
    condition: str
    task: str
    start_ms: int
    follows: bool = False

    @property
    def session_id(self) -> str:
        return f"{self.participant}-{self.name}"


def _identifier(value: str, what: str) -> str:
    if not _ID.fullmatch(value or ""):
        raise FolderError(f"{what} must be letters, digits, - or _ (up to 64), such as P01 or S01: {value!r}")
    return value


def _json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def alone(out: Path, participant: str, session: str, condition: str = "", task: str = "") -> Target:
    """A new session folder for recording without StudyTrace: <out>/<participant>/<session>."""
    folder = Path(out) / _identifier(participant, "The participant") / _identifier(session, "The session")
    if (folder / "session.json").exists():
        raise FolderError(f"{folder} is a StudyTrace session; record it with --session to follow it")
    folder.mkdir(parents=True, exist_ok=True)
    # A recorder restarted into the same folder keeps the start it had, so mono and the window stay as they were.
    saved = _json(folder / RECORDER / STATE)
    start = saved.get("startMs")
    if type(start) is int:
        was = (saved.get("condition", ""), saved.get("task", ""))
        if was != (condition, task):
            raise FolderError(
                f"{folder} was recorded with condition {was[0]!r} and task {was[1]!r}; give the same, or record into a "
                f"new session"
            )
        return Target(folder, participant, session, condition, task, start)
    return Target(folder, participant, session, condition, task, now_ms())


def host_state(session: Path) -> dict:
    """session.json of the session being followed, or {} when it is gone or unreadable."""
    return _json(Path(session) / "session.json")


def follow(session: Path) -> Target | None:
    """The target for a running StudyTrace session, or None while it is still starting.

    Its time window is StudyTrace's (metadata.json created_unix_ms), so no event falls outside the session."""
    session = Path(session)
    state = host_state(session)
    if not state:
        raise FolderError(f"{session} has no session.json: start the session in StudyGaze or StudyTrace first")
    if state.get("participant") != session.parent.name or state.get("session") != session.name:
        raise FolderError(f"{session}/session.json names another session")
    if state.get("end_flash_attempted") or _json(session / "metadata.json").get("ended_unix_ms"):
        raise FolderError(f"{session} has already stopped")
    if state.get("startup_in_progress") is not False:
        return None
    start = _json(session / "metadata.json").get("created_unix_ms") or state.get("start_unix_ms")
    if type(start) is not int:
        raise FolderError(f"{session} does not say when it started")
    plan = _json(session / "studygaze-study.json")
    condition = plan.get("condition") if isinstance(plan.get("condition"), str) else ""
    task = plan.get("taskId") if isinstance(plan.get("taskId"), str) else ""
    return Target(session, session.parent.name, session.name, condition, task, start, follows=True)


def host_ended_ms(target: Target) -> int | None:
    """When the followed session ended (metadata.json ended_unix_ms), once its host has written it."""
    ended = _json(target.session / "metadata.json").get("ended_unix_ms") if target.follows else None
    return ended if type(ended) is int else None


def host_status(target: Target) -> str:
    """'running', 'stopped' (the host marked its end), or 'unknown' (session.json is gone or unreadable)."""
    state = host_state(target.session)
    if not state:
        return "unknown"
    return "stopped" if state.get("end_flash_attempted") or host_ended_ms(target) else "running"


def iso(unix_ms: int) -> str:
    moment = datetime.fromtimestamp(unix_ms / 1000, tz=timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{unix_ms % 1000:03d}Z"


def manifest(policy: str) -> dict:
    captures = [
        "When the participant prompted a coding agent, when it answered, and which tools it ran, with sizes, times, "
        "tokens and cost, as the agent's own telemetry reports them.",
        "Whether each tool call was allowed or refused, and whether a setting or the participant decided.",
        "Nothing that identifies the participant's account: the e-mail, account and computer names the agent sends "
        "are dropped.",
    ]
    if policy == "redacted":
        captures.append(
            "The text of prompts, replies and tool calls the agent sends, with known secrets and e-mail addresses "
            "masked."
        )
    elif policy == "full":
        captures.append("The text of prompts, replies and tool calls the agent sends, as sent.")
    return {
        "contract": 1,
        "recorder": RECORDER,
        "title": "StudyAgent",
        "version": __version__,
        "captures": captures,
        "content": policy,
        "events": [EVENTS],
    }


def _private_write(path: Path, data: bytes) -> None:
    """Replace a file atomically, readable by its owner only, never through a link."""
    temp = path.with_name(f".{path.name}.tmp")
    if temp.is_symlink() or temp.exists():
        temp.unlink()
    with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, path)


def _lock(folder: Path):
    """Hold the folder's lock file for as long as the recorder runs, so two recorders never number one file."""
    try:
        import fcntl
    except ImportError:  # Windows, where StudyAgent is not tested
        return None
    handle = os.fdopen(os.open(folder / LOCK, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600), "r+b")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        raise FolderError(f"Another StudyAgent is recording into {folder}") from None
    return handle


class Writer:
    """Numbers and appends events for one session; safe to use from several threads, and to restart.

    Rows are appended whole or not at all: when the disk fails, the file is cut back to where it was and nothing is
    numbered, so the agent's retry writes each row once and seq stays contiguous."""

    def __init__(self, target: Target, policy: str):
        self.target, self.policy = target, policy
        self.folder = target.session / RECORDER
        if self.folder.is_symlink():
            raise FolderError(f"Refusing a linked {self.folder}")
        self.folder.mkdir(exist_ok=True)
        self._held = _lock(self.folder)  # before anything in the folder changes
        try:
            self._open(policy)
        except BaseException:
            self.close()
            raise

    def _open(self, policy: str) -> None:
        self.path = self.folder / EVENTS
        if self.path.is_symlink():
            raise FolderError(f"Refusing a linked {self.path}")
        old = _json(self.folder / "recorder.json")
        if old.get("content") is None and self.path.exists() and self.path.stat().st_size:
            raise FolderError(
                f"{self.folder} holds events but no readable recorder.json, so their content policy is unknown; record "
                f"into a new session"
            )
        if old.get("content") not in (None, policy):
            raise FolderError(
                f"{self.folder} was recorded under the {old['content']} content policy; record into a new session "
                f"instead of mixing policies"
            )
        self.lock = threading.Lock()
        self.seq, self.top = self._scan()
        state = _json(self.folder / STATE)
        sessions = state.get("sessions")
        self.sessions: dict[str, int] = {
            k: v for k, v in (sessions if isinstance(sessions, dict) else {}).items() if type(v) is int
        }
        # What the adapters knew before a restart (hashed IDs only), read back by the receiver.
        self.saved = {k: state[k] for k in ("announced", "codexMain") if isinstance(state.get(k), list)}
        self.pending: dict[str, Event] = {}  # an agent session's start, held until its first event in the window
        self.counts: dict[str, int] = {}
        self.outside = 0
        self.unsaved_state = 0  # times .state.json could not be written; the rows themselves were
        self._rescan = False
        _private_write(self.folder / "recorder.json", (json.dumps(manifest(policy), indent=2) + "\n").encode())

    def close(self) -> None:
        """Let another recorder take the folder."""
        if getattr(self, "_held", None) is not None:
            self._held.close()
            self._held = None

    def _scan(self) -> tuple[int, int]:
        """The seq after the last readable row, and the highest agent-session number in the rows. A row cut off by a
        crash takes no number, so StudyTrace reports one bad row and no gap."""
        after = top = 0
        if not self.path.exists():
            return after, top
        with self.path.open("rb") as handle:
            for line in handle:
                try:
                    row = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if not isinstance(row, dict):
                    continue
                seq = row.get("seq")
                if type(seq) is int and seq >= after:
                    after = seq + 1
                payload = row.get("payload")
                number = payload.get("agentSession") if isinstance(payload, dict) else None
                if type(number) is int and number > top:
                    top = number
        return after, top

    def _row(self, event: Event, seq: int, sessions: dict[str, int]) -> str:
        if event.agent_session not in sessions:  # past every number in the rows, also ones .state.json missed
            sessions[event.agent_session] = max(self.top, *sessions.values(), 0) + 1
        payload = {**event.payload, "agentSession": sessions[event.agent_session]}
        row = {
            "v": 6,
            "ts": iso(event.unix_ms),
            "mono": event.unix_ms - self.target.start_ms,
            "sessionId": self.target.session_id,
            "participantId": self.target.participant,
            "condition": self.target.condition,
            "seq": seq,
            "type": event.type,
            "payload": payload,
            "source": RECORDER,
        }
        if self.target.task:
            row["taskId"] = self.target.task
        return json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"

    def write(self, events: list[Event], *, until_ms: int | None = None, adapters: dict | None = None) -> int:
        """Append the events inside the session window; returns how many were written. ``adapters`` is what the
        adapters know (hashed IDs), kept so a restarted recorder reads the same agent sessions the same way. Raises
        OSError when the rows could not be saved; then nothing was written or numbered."""
        # A followed session ends when its host says: nothing after that time is written, however late the recorder
        # notices the stop, so every row stays inside the window StudyTrace reads.
        ended = host_ended_ms(self.target)
        if ended is not None:
            until_ms = ended if until_ms is None else min(until_ms, ended)
        until_ms = LAST_MS if until_ms is None else min(until_ms, LAST_MS)
        with self.lock:
            if self._rescan:  # a failed write could not be undone: number after what reached the file
                self.seq, self.top = self._scan()
                self._rescan = False
            seq, sessions, pending = self.seq, dict(self.sessions), dict(self.pending)
            lines, counts, outside = [], {}, 0
            for event in events:
                early = event.unix_ms < self.target.start_ms
                if early and event.type == "agent_session_meta":
                    # An agent opened before the session started: its start is written with its first event inside.
                    pending[event.agent_session] = event
                    continue
                if early or event.unix_ms > until_ms:
                    outside += 1
                    continue
                held = pending.pop(event.agent_session, None)
                for row in ([replace(held, unix_ms=event.unix_ms)] if held else []) + [event]:
                    lines.append(self._row(row, seq, sessions))
                    counts[row.type] = counts.get(row.type, 0) + 1
                    seq += 1
            if lines:
                self._append("".join(lines).encode("utf-8", "replace"))
            self.seq, self.sessions, self.pending = seq, sessions, pending
            self.outside += outside
            for kind, n in counts.items():
                self.counts[kind] = self.counts.get(kind, 0) + n
            if adapters:
                self.saved = adapters
            if lines or adapters:
                # A start still held is not saved as announced, so a restarted recorder announces it again.
                saved = {**self.saved, "announced": [a for a in self.saved.get("announced", []) if a not in pending]}
                state = {"sessions": self.sessions, **saved, "startMs": self.target.start_ms}
                state.update(condition=self.target.condition, task=self.target.task)
                try:
                    _private_write(self.folder / STATE, json.dumps(state).encode())
                except OSError:
                    self.unsaved_state += 1  # the rows are saved; only a restart would miss what this file says
        return len(lines)

    def _append(self, data: bytes) -> None:
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
        try:
            size = os.fstat(fd).st_size
            if size and os.pread(fd, 1, size - 1) != b"\n":
                data = b"\n" + data  # a row cut off by a crash stays a line of its own
            try:
                view = memoryview(data)
                while view:
                    view = view[os.write(fd, view) :]
                os.fsync(fd)
            except OSError:
                try:
                    os.ftruncate(fd, size)
                except OSError:
                    self._rescan = True
                raise
        finally:
            os.close(fd)
