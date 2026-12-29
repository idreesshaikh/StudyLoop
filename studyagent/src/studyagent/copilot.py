"""GitHub Copilot CLI's spans, read from the file it writes them to, as Records for the adapters.

Copilot CLI exports traces and metrics, no log records, and does not send them to an http:// endpoint at all
(`copilot help monitoring`, 1.0.80), so StudyAgent cannot receive them as it receives the other agents' records.
Copilot can write every span to a JSON-lines file instead (COPILOT_OTEL_FILE_EXPORTER_PATH), within about five
seconds of the span's end, and StudyAgent reads it. Each turn the participant starts is one trace, whose root span
(invoke_agent) ends last. A trace is read once its root has come, so a subagent's spans can be told from the
participant's conversation; a turn therefore reaches the folder when it ends, dated when each part happened.

The whole file is read, also what Copilot wrote before the recording started: the session's time window keeps only
what happened in the session, so a restarted recorder misses nothing. The file is emptied when the recording stops,
so the raw spans do not stay on the computer.

Attribute names are from Copilot CLI 1.0.80: its records, and its runtime (prebuilds/darwin-arm64/runtime.node).
"""

from __future__ import annotations

import errno
import fcntl
import json
import os
import re
import stat
from pathlib import Path

from .otlp import Record

DEFAULT_FILE = Path.home() / ".studyagent" / "copilot-otel.jsonl"
MAX_READ = 64 * 1024 * 1024  # read per call; the rest is read on the next
MAX_LINE = 16 * 1024 * 1024  # a longer line is not a span, and is skipped
MAX_TRACE = 5_000  # spans held for one turn; past this the turn is read as it is
MAX_HELD = 20_000  # spans held for all open turns together; past this the oldest turn is read as it is
# Text no adapter reads, dropped as a line is read: Copilot's system prompt and tool list come with every model call
# and would fill memory over a long turn.
_HEAVY = ("gen_ai.system_instructions", "gen_ai.tool.definitions")
# Each model call's input is the whole conversation so far; only a turn's own invoke_agent span has its prompt read.
_INPUT = "gen_ai.input.messages"
_PROMPT = "github.copilot.user.message"  # the event on a turn's own invoke_agent span, never on a subagent's
_COMPACTION = ("github.copilot.session.compaction_complete", "github.copilot.session.truncation")
# What Copilot wraps around the participant's text in the model's input.
_WRAPPERS = re.compile(r"<current_datetime>[^<]*</current_datetime>|<system_reminder>[\s\S]*?</system_reminder>")


class Tail:
    """The complete lines added to a file another program appends to, also after it was emptied or replaced."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.offset, self.held, self.rest = 0, None, b""
        self.skipped = 0  # lines that were not a JSON object

    def empty(self) -> None:
        """Empty the file. It is cut to nothing, not removed: Copilot keeps appending to the file it opened. Raises
        OSError, leaving the file as it is, when it is a link or does not hold Copilot's spans."""
        try:
            fd = os.open(self.path, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return
        except OSError as error:
            if error.errno == errno.ELOOP:
                raise OSError(errno.ELOOP, "it is a symbolic link; left as it is") from None
            raise
        with os.fdopen(fd, "r+b") as handle:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise OSError(errno.EINVAL, "it is not a regular file; left as it is")
            first = handle.readline(MAX_LINE).strip(b"\0 \t\r\n")
            if first and not _copilot_line(first):
                raise OSError(errno.EINVAL, "it does not hold Copilot CLI's spans; left as it is")
            handle.truncate(0)
        self.offset, self.rest = 0, b""

    def read(self) -> list[dict]:
        try:
            handle = open(self.path, "rb")
        except FileNotFoundError:
            return []
        replaced = not self.held or not os.path.sameopenfile(handle.fileno(), self.held.fileno())
        if replaced or os.fstat(handle.fileno()).st_size < self.offset:  # or emptied by someone
            self.offset, self.rest = 0, b""
        if self.held:
            self.held.close()
        self.held = handle  # while it is open, no other file can get its number
        handle.seek(self.offset)
        data = handle.read(MAX_READ)
        self.offset += len(data)
        lines = (self.rest + data).split(b"\n")
        self.rest = lines.pop()
        if len(self.rest) > MAX_LINE:
            self.rest, self.skipped = b"", self.skipped + 1
        out = []
        for line in lines:
            line = line.strip(b"\0 \t\r")
            if not line:
                continue
            try:
                item = json.loads(line)
            except (ValueError, RecursionError):
                item = None
            if isinstance(item, dict):
                out.append(item)
            else:
                self.skipped += 1
        return out


def _copilot_line(line: bytes) -> bool:
    """Whether a line is one Copilot CLI writes: a span or a metric."""
    try:
        item = json.loads(line)
    except (ValueError, RecursionError):
        return False
    return isinstance(item, dict) and item.get("type") in ("span", "metric")


def _events(span: dict) -> list[dict]:
    raw = span.get("events")
    return [e for e in raw if isinstance(e, dict)] if isinstance(raw, list) else []


def _top(span: dict) -> bool:
    """Whether the span is a turn's own invoke_agent: it carries the prompt, or nothing is above it."""
    if not str(span.get("name", "")).startswith("invoke_agent"):
        return False
    return not span.get("parentSpanId") or any(e.get("name") == _PROMPT for e in _events(span))


class Traces:
    """Spans held by trace until the participant's turn ends."""

    def __init__(self):
        self.held: dict[str, list[dict]] = {}
        self.count = 0

    def add(self, items: list[dict]) -> list[list[dict]]:
        """Take lines from the file; returns the turns that ended."""
        done = []
        for span in items:
            trace = span.get("traceId")
            if span.get("type", "span") != "span" or not isinstance(trace, str):
                continue  # a metric
            attrs = span.get("attributes")
            if isinstance(attrs, dict):
                for heavy in _HEAVY:
                    attrs.pop(heavy, None)
                if not str(span.get("name", "")).startswith("invoke_agent"):
                    attrs.pop(_INPUT, None)
            held = self.held.setdefault(trace, [])
            held.append(span)
            self.count += 1
            if _top(span) or len(held) >= MAX_TRACE:
                done.append(self._pop(trace))
            while self.count > MAX_HELD:  # turns whose root never came: the oldest is read as it is
                done.append(self._pop(next(iter(self.held))))
        return done

    def _pop(self, trace: str) -> list[dict]:
        spans = self.held.pop(trace)
        self.count -= len(spans)
        return spans

    def flush(self) -> list[list[dict]]:
        """The turns still open when the recording stops, read as they are."""
        done, self.held, self.count = list(self.held.values()), {}, 0
        return done


def _ms(stamp) -> int | None:
    """Milliseconds since 1970 from a [seconds, nanoseconds] pair, as the file holds span and event times."""
    if not (isinstance(stamp, list) and len(stamp) == 2 and all(type(x) is int for x in stamp)):
        return None
    seconds, nanos = stamp
    return seconds * 1000 + nanos // 1_000_000 if 0 < seconds < 253_402_300_800 and 0 <= nanos < 10**9 else None


def _json_list(raw) -> list:
    if not isinstance(raw, str) or len(raw) > MAX_LINE:
        return []
    try:
        found = json.loads(raw)
    except (ValueError, RecursionError):
        return []
    return found if isinstance(found, list) else []


def _texts(message) -> list[str]:
    parts = message.get("parts") if isinstance(message, dict) else None
    return [p["content"] for p in parts if isinstance(p, dict) and p.get("type") == "text"
            and isinstance(p.get("content"), str)] if isinstance(parts, list) else []  # fmt: skip


def prompt(raw, back: int = 1) -> str | None:
    """The participant's text from a turn's gen_ai.input.messages, without the date and reminders Copilot adds: the
    last user message, or the one ``back`` from the end. None when Copilot was not set to send text."""
    users = [m for m in _json_list(raw) if isinstance(m, dict) and m.get("role") == "user"]
    if not 1 <= back <= len(users):
        return None
    return _WRAPPERS.sub("", "\n".join(_texts(users[-back]))).strip()


def reply(raw) -> str | None:
    """The text a model call showed the participant (gen_ai.output.messages), without its tool calls."""
    found = [t for m in _json_list(raw) if isinstance(m, dict) and m.get("role") == "assistant" for t in _texts(m)]
    return "\n\n".join(found) or None


def records(trace: list[dict]) -> list[Record]:
    """The Records of one turn: the prompt, each model call, tool call and permission, interrupts and compactions,
    and the turn's end. A span below an invoke_agent other than the turn's own is a subagent's: helper. A root
    invoke_agent without the participant's prompt is not the participant's turn, so everything below it is a
    helper's."""
    by_id = {s["spanId"]: s for s in trace if isinstance(s.get("spanId"), str)}
    root = next((s for s in trace if _top(s)), None)  # None while the turn is still running
    top = root if root is not None and any(e.get("name") == _PROMPT for e in _events(root)) else None
    attrs_of = {id(s): _dict(s.get("attributes")) for s in trace}
    # A model call's span stays open while the tools it asked for run, approvals included, so its answer is dated
    # by the first tool started inside it (its siblings), and by its end when it asked for none.
    tool_starts: dict[str, list[int]] = {}
    for s in trace:
        parent, begun = s.get("parentSpanId"), _ms(s.get("startTime"))
        if isinstance(parent, str) and begun is not None and _operation(s, attrs_of[id(s)]) == "execute_tool":
            tool_starts.setdefault(parent, []).append(begun)
    conversation = next(
        (a["gen_ai.conversation.id"] for a in attrs_of.values() if isinstance(a.get("gen_ai.conversation.id"), str)),
        None,
    )

    def helper(span: dict) -> bool:
        if root is not None and top is None:
            return True
        seen, parent = set(), span.get("parentSpanId")
        while isinstance(parent, str) and parent in by_id and parent not in seen:
            seen.add(parent)
            above = by_id[parent]
            if above is not top and str(above.get("name", "")).startswith("invoke_agent"):
                return True
            parent = above.get("parentSpanId")
        return False

    out: list[Record] = []
    interrupted = False
    for span in trace:
        attrs = attrs_of[id(span)]
        version = _dict(_dict(span.get("resource")).get("attributes")).get("service.version")
        start, end = _ms(span.get("startTime")), _ms(span.get("endTime"))
        name, operation, parent = str(span.get("name", "")), _operation(span, attrs), span.get("parentSpanId")
        if operation == "chat" and start is not None and end is not None and isinstance(parent, str):
            end = min((t for t in tool_starts.get(parent, ()) if start < t <= end), default=end)
        mine = {
            "gen_ai.conversation.id": attrs.get("gen_ai.conversation.id") or conversation,
            "studyagent.helper": helper(span),
            "studyagent.failed": _dict(span.get("status")).get("code") == 2,  # OpenTelemetry's ERROR
            "studyagent.duration_ms": end - start if start is not None and end is not None else None,
        }
        found: list[tuple[str, int | None, dict]] = []  # (name, time, attributes) of the span's records
        events = _events(span)
        if span is top:
            said = [e for e in events if e.get("name") == _PROMPT]
            for k, event in enumerate(said):  # more than one if the participant wrote again while it worked
                at = {**attrs, **_dict(event.get("attributes")), "studyagent.prompt_back": len(said) - k}
                found.append(("user_message", _ms(event.get("time")) or start, at))
        elif operation in ("chat", "execute_tool"):
            found.append((operation, end, attrs))
        elif name == "permission":
            asked = _dict(_dict(by_id.get(parent) if isinstance(parent, str) else None).get("attributes"))
            found.append(("permission", end, {**attrs, "studyagent.tool": asked.get("gen_ai.tool.name")}))
        for event in events:
            kind, when, said = event.get("name"), _ms(event.get("time")), _dict(event.get("attributes"))
            if kind == "github.copilot.session.abort":
                interrupted = interrupted or not mine["studyagent.helper"]
                found.append(("abort", when, said))
            elif kind in _COMPACTION:
                found.append(("compaction", when, {**said, "studyagent.truncation": kind.endswith("truncation")}))
        if span is top:
            found.append(("turn_end", end, {**attrs, "studyagent.interrupted": interrupted}))
        resource = {"service.name": "github-copilot", "service.version": version}
        out.extend(Record(f"copilot.{n}", when, {**a, **mine}, resource) for n, when, a in found if when is not None)
    return sorted(out, key=lambda r: r.unix_ms)  # the file holds spans as they end; rows follow the turn's order


def _dict(raw) -> dict:
    return raw if isinstance(raw, dict) else {}


def _operation(span: dict, attrs: dict) -> str:
    named = attrs.get("gen_ai.operation.name")
    return named if isinstance(named, str) else str(span.get("name", "")).split(" ")[0]


class CopilotFile:
    """Copilot CLI's telemetry file, read into a recording: read every half second while it runs, read to its end
    when it stops, and then emptied, so the raw spans do not stay on the computer."""

    def __init__(self, path: Path, take, refuse):
        self.tail, self.traces, self.waiting = Tail(path), Traces(), []
        self.take, self.refuse = take, refuse  # Recording.take_records and Recording.refuse
        self.lock = None

    def start(self) -> None:
        """Claim the file. Raises OSError when another StudyAgent is reading it: each would take the other's turns,
        and the first to stop would empty what the other had not read."""
        lock = Path(f"{self.tail.path}.lock")
        lock.parent.mkdir(parents=True, exist_ok=True)
        handle = open(lock, "a")  # noqa: SIM115 - held for the whole recording
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            raise OSError(
                errno.EBUSY,
                f"Another StudyAgent is reading Copilot CLI's file {self.tail.path}; give each recording its own "
                "--copilot-file",
            ) from None
        self.lock = handle

    def step(self, final: bool = False) -> None:
        while True:
            before = self.tail.offset
            try:
                items = self.tail.read()
            except OSError as error:
                self.refuse(f"Copilot CLI's file {self.tail.path} could not be read ({error.strerror or error})")
                items = []
            self.waiting += self.traces.add(items)
            if not final or self.tail.offset - before < MAX_READ:  # at the stop, read to the end of the file
                break
        if final:
            self.waiting += self.traces.flush()
        while self.waiting:  # one turn at a time, so a turn that cannot be read costs only itself
            try:
                self.take(records(self.waiting[0]))
            except OSError as error:  # the disk: kept, and tried again on the next step
                self.refuse(f"events that could not be saved ({error.strerror or error})")
                return
            except Exception as error:  # a span no adapter foresaw: dropped, and the recording goes on
                self.refuse(f"a Copilot CLI turn StudyAgent could not read ({type(error).__name__})")
            self.waiting.pop(0)

    def stop(self) -> None:
        """Read the rest, then empty the file, unless some of it could not be saved."""
        self.step(final=True)
        try:
            if self.waiting:
                self.refuse(f"Copilot CLI's file {self.tail.path} was not emptied: some of it could not be saved")
            else:
                try:
                    self.tail.empty()
                except OSError as error:
                    self.refuse(f"Copilot CLI's file {self.tail.path} was not emptied ({error.strerror or error})")
        finally:
            if self.lock is not None:
                self.lock.close()
                self.lock = None
