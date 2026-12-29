"""studyagent: record a participant's coding-agent session from the agent's own telemetry.

studyagent record --follow recordings/P01/S01      follow a StudyGaze or StudyTrace session
studyagent record --out recordings --participant P01 --session S01      record alone
studyagent connect claude|codex|gemini|copilot --token ...             settings for the agent
studyagent check recordings/P01/S01                 what a recording holds, and any problem
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import signal
import sys
import threading
import time
from collections import Counter
from pathlib import Path

from . import __version__
from .agents import POLICIES
from .connect import AGENTS, lines
from .copilot import DEFAULT_FILE, CopilotFile
from .folder import EVENTS, RECORDER, FolderError, Writer, alone, follow, host_status
from .otlp import now_ms
from .receiver import Recording, bind, start

DEFAULT_PORT = 4319  # next to OTLP/HTTP's 4318, so a collector already running there is left alone
# The last batch after a session stops is still taken: agents export every second, Copilot CLI every five (also
# when it has not yet written its first spans, and so made its file).
GRACE_S = 6.0
# Payload keys that must never appear, whatever the policy: they identify the participant or their computer. Any
# dotted key is an agent's own attribute name, which StudyAgent never copies into a row.
IDENTITY = (
    "user.email", "email", "user.account_uuid", "user.account_id", "organization.id", "host.name", "user.id",
    "installation.id", "enduser.pseudo.id", "github.copilot.git.repository", "github.copilot.git.branch",
    "github.copilot.git.commit_sha", "github.copilot.github.org", "github.copilot.context.skills",
)  # fmt: skip
TEXT_KEYS = ("text", "arguments", "output")


def _say(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _token(value: str | None) -> str | None:
    if value is None:
        return secrets.token_urlsafe(16)
    return None if value == "none" else value


def _connect_help(port: int, token: str | None, policy: str, copilot_file: Path) -> str:
    return (
        "Before the participant starts a coding agent, run these in their terminal (one agent is enough):\n\n"
        f"Claude Code:\n{lines('claude', port, token, policy)}\n\n"
        f"Codex (start it with these options):\n{lines('codex', port, token, policy)}\n\n"
        f"GitHub Copilot CLI:\n{lines('copilot', port, token, policy, copilot_file=copilot_file)}\n\n"
        f"Gemini CLI (not yet checked with a running Gemini CLI):\n{lines('gemini', port, token, policy)}\n"
    )


def record(args) -> int:
    token = _token(args.token)
    stop = threading.Event()
    # Both are handled, so Ctrl-C works also when a script started StudyAgent with interrupts ignored.
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda *_: stop.set())
    try:
        server = bind(args.port)  # first, so a port in use stops StudyAgent before any folder is touched
    except OSError as error:
        _say(f"Port {args.port} is not free ({error.strerror}); choose another with --port")
        return 2
    try:
        if args.follow:
            target = None
            _say(f"Waiting for {args.follow} to start recording (Ctrl-C to quit)")
            while target is None and not stop.is_set():
                try:
                    target = follow(Path(args.follow))
                except FolderError as error:
                    if "no session.json" not in str(error):
                        raise
                if target is None:
                    stop.wait(0.5)
            if target is None:
                server.server_close()
                return 1
        else:
            target = alone(Path(args.out), args.participant, args.session, args.condition, args.task)
        writer = Writer(target, args.policy)
    except FolderError as error:
        server.server_close()
        _say(str(error))
        return 2
    except KeyboardInterrupt:
        server.server_close()
        return 1
    copilot_file = _absolute(args.copilot_file)
    if copilot_file == DEFAULT_FILE:
        copilot_file.parent.mkdir(mode=0o700, exist_ok=True)  # the raw spans are the participant's: theirs alone
    recording = Recording(writer, args.policy, token, log=_say)
    copilot = CopilotFile(copilot_file, recording.take_records, recording.refuse)
    try:
        copilot.start()
    except OSError as error:
        server.server_close()
        writer.close()
        _say(error.strerror or str(error))
        return 2
    start(server, recording)
    _say(f"StudyAgent {__version__} is recording {target.session_id} into {writer.folder} ({args.policy}).")
    _say(_connect_help(args.port, token, args.policy, copilot_file))
    unknown = 0
    try:
        while not stop.is_set():
            if target.follows:
                status = host_status(target)
                # A missing or unreadable session.json counts only on the third reading in a row, so one failed read
                # cannot end hours of recording; the host's own end marker ends it at once.
                unknown = unknown + 1 if status == "unknown" else 0
                if status == "stopped" or unknown >= 3:
                    _say("The session stopped.")
                    break
            copilot.step()
            stop.wait(0.5)
    except KeyboardInterrupt:
        pass
    recording.until_ms = now_ms()
    time.sleep(GRACE_S)
    copilot.stop()
    server.shutdown()
    server.server_close()
    writer.close()
    _say(_summary(writer, recording))
    return 0


def _summary(writer: Writer, recording: Recording) -> str:
    parts = [f"{writer.seq} events in {writer.path}"]
    if writer.counts:
        parts.append(", ".join(f"{n} {kind}" for kind, n in sorted(writer.counts.items())))
    if writer.outside:
        parts.append(f"{writer.outside} outside the session time, not kept")
    if writer.unsaved_state:
        parts.append(f"{RECORDER}/.state.json could not be saved {writer.unsaved_state} times (the events were)")
    if recording.refused:
        parts.append("refused: " + "; ".join(f"{n}× {why}" for why, n in recording.refused.items()))
    if recording.state.unknown:
        top = Counter(recording.state.unknown).most_common(6)
        parts.append("not read: " + ", ".join(f"{name} ({n})" for name, n in top))
    return "\n".join(parts)


def check_folder(path: Path) -> tuple[dict, list[str]]:
    """Counts and problems for a studyagent-live folder (or the session folder holding one)."""
    folder = path / RECORDER if (path / RECORDER).is_dir() else path
    problems: list[str] = []
    try:
        manifest = json.loads((folder / "recorder.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}, [f"{folder} has no readable recorder.json"]
    policy = manifest.get("content")
    counts: Counter = Counter()
    expected, sessions = 0, set()
    try:
        handle = (folder / EVENTS).open("rb")
    except OSError:
        return {"events": 0}, []
    with handle:
        for number, line in enumerate(handle, 1):
            try:
                row = json.loads(line)
            except ValueError:
                problems.append(f"row {number} is not JSON (cut off by a crash?)")
                continue
            if row.get("seq") != expected:
                problems.append(f"row {number}: seq {row.get('seq')} where {expected} was expected")
            expected = (row.get("seq") if isinstance(row.get("seq"), int) else expected) + 1
            if row.get("source") != RECORDER or row.get("v") != 6:
                problems.append(f"row {number} is not a StudyAgent v6 event")
            payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
            if found := [k for k in payload if k in IDENTITY or "." in k]:
                problems.append(f"row {number} keeps {', '.join(found)}")
            if policy == "metadata-only" and (found := [k for k in TEXT_KEYS if k in payload]):
                problems.append(f"row {number} keeps {', '.join(found)} under metadata-only")
            counts[row.get("type")] += 1
            sessions.add((payload.get("agent"), payload.get("agentSession")))
    return {"events": sum(counts.values()), "agentSessions": len(sessions), "byType": dict(counts)}, problems


def check(args) -> int:
    summary, problems = check_folder(Path(args.folder))
    print(json.dumps(summary, indent=2))
    for problem in problems[:20]:
        print(f"problem: {problem}")
    if len(problems) > 20:
        print(f"... {len(problems) - 20} more problems")
    return 1 if problems else 0


def connect(args) -> int:
    token = _token(args.token) if args.token else None
    print(lines(args.agent, args.port, token, args.policy, args.format, copilot_file=_absolute(args.copilot_file)))
    return 0


def _absolute(path: str) -> Path:
    """The path as Copilot CLI must be given it: it reads ~ and relative paths against its own folder, not this one.
    Links are kept, so StudyAgent can refuse to empty one."""
    return Path(os.path.abspath(Path(path).expanduser()))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="studyagent", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--version", action="version", version=f"studyagent {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("record", help="record coding-agent telemetry into a session folder")
    where = p.add_mutually_exclusive_group(required=True)
    where.add_argument(
        "--follow", metavar="SESSION", help="a StudyGaze or StudyTrace session folder: <participant>/<session>"
    )
    where.add_argument("--out", metavar="FOLDER", help="record alone into FOLDER/<participant>/<session>")
    p.add_argument("--participant", help="with --out: participant ID, such as P01")
    p.add_argument("--session", help="with --out: session ID, such as S01")
    p.add_argument("--condition", default="", help="with --out: the condition, as the protocol names it")
    p.add_argument("--task", default="", help="with --out: the task ID")
    p.add_argument("--policy", choices=POLICIES, default="metadata-only", help="which text is kept (default: none)")
    p.add_argument("--port", type=int, default=DEFAULT_PORT)
    p.add_argument("--token", help="the token agents must send (default: a new random one; 'none' takes any)")
    p.add_argument(
        "--copilot-file", default=str(DEFAULT_FILE), help=f"the file Copilot CLI writes its spans to ({DEFAULT_FILE})"
    )
    p.set_defaults(run=record)

    p = sub.add_parser("connect", help="print the settings that point an agent at StudyAgent")
    p.add_argument("agent", choices=AGENTS)
    p.add_argument("--port", type=int, default=DEFAULT_PORT)
    p.add_argument("--token", help="the token printed by `studyagent record`")
    p.add_argument("--policy", choices=POLICIES, default="metadata-only")
    p.add_argument(
        "--format",
        choices=("shell", "json", "toml"),
        default="shell",
        help="json: Claude Code's settings (--settings or settings.json); toml: Codex's config.toml",
    )
    p.add_argument("--copilot-file", default=str(DEFAULT_FILE), help="copilot: the file StudyAgent reads")
    p.set_defaults(run=connect)

    p = sub.add_parser("check", help="what a recording holds, and any problem")
    p.add_argument("folder")
    p.set_defaults(run=check)

    args = parser.parse_args(argv)
    if args.command == "record" and args.out and not (args.participant and args.session):
        parser.error("--out needs --participant and --session")
    return args.run(args)


if __name__ == "__main__":
    raise SystemExit(main())
