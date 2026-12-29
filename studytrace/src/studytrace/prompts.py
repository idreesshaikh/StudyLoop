"""What the participants asked an AI and what it answered, one row per prompt, to sort them by hand:

    studytrace prompts --root recordings --out reading-prompts.csv

The file holds what people wrote, so it is no part of ``studytrace export``: read it before you share it. StudyBrowser
left out what looks like a password. A coding agent's log can be kept without words; then they are missing here too.
"""

import argparse
import csv
from bisect import bisect_right
from pathlib import Path

from .agent_transcripts import _ms
from .ai_use import SITES, _agents, _is_prompt
from .methods_report import _finished, _n
from .study_tables import WHO, grouped, turns_of, whose, write
from .timeline import _integer_ms, _jsonl, _session_window

FIELDS = {
    **WHO,
    "prompt_number": "Which of the session's prompts it was, 1 for the first",
    "sent_s": "When it was sent, from the session's start, in seconds",
    "ai": "The AI it went to",
    "chat": "The conversation's address on that website; empty for a coding agent",
    "model": "The model that answered a coding agent's prompt; a website doesn't say it",
    "prompt": "What the participant wrote; empty when the agent's log was kept without words",
    "answer": "What the AI answered before the next prompt, as text, cut at 32,000 characters",
    "answer_looked_ms": "Total length of the fixations on that answer, in ms; empty without an eye tracker",
}
SOMETIMES = ("chat", "model", "answer_looked_ms")  # left out where no row has them
CELL = 32_000  # characters; a spreadsheet's cell holds 32,767


def _short(text: str) -> str:
    text = text.strip()
    return text if len(text) <= CELL else text[:CELL].rstrip() + " […]"


def _looked(session: Path) -> dict[str, int]:
    """How long each answer on a web page was looked at (ms), once its session's fixations were matched with them."""
    path = session / "derived" / "chat_answers.csv"
    if path.is_symlink() or not path.is_file():
        return {}
    with path.open(encoding="utf-8", newline="") as f:
        return {row["answer"]: int(row["dwell_ms"]) for row in csv.DictReader(f) if row.get("dwell_ms")}


def _chats(session: Path, start: float, end: float, looked: dict[str, int]) -> list[dict]:
    """The prompts on web pages, each with what the AI answered in the same tab before the next one."""
    said: dict[tuple, dict] = {}  # each message, as it last was
    tabs: dict[tuple, dict] = {}  # the newest prompt of each tab
    for row in _jsonl(session / "browser" / "events.jsonl"):
        ms, role = _integer_ms(row.get("t")), row.get("role")
        if row.get("k") != "chat" or role not in ("user", "assistant") or ms is None:
            continue
        tab, ident = (row.get("tabId"), row.get("frameId")), row.get("messageId")
        key = (*tab, ident) if ident else (*tab, row.get("conversation"), row.get("index"))
        text = str(row.get("text") or "")
        if key in said:
            said[key]["text"] = text
        elif row.get("initial") is not True and not row.get("revision") and start <= ms <= end:
            said[key] = message = {"text": text, "id": ident}
            if role == "user":
                site = str(row.get("site") or "")
                tabs[tab] = {"at": ms, "ai": SITES.get(site, site or "AI chat page"), "asked": message, "said": []}
                said[key]["turn"] = tabs[tab]
                tabs[tab]["chat"] = row.get("conversation")
            elif tab in tabs:
                tabs[tab]["said"].append(message)
                tabs[tab]["chat"] = row.get("conversation")  # a new chat has its address once it is answered
    return [
        {
            "at": turn["at"],
            "ai": turn["ai"],
            "chat": turn["chat"],
            "prompt": _short(turn["asked"]["text"]),
            "answer": _short("\n\n".join(message["text"] for message in turn["said"])),
            "answer_looked_ms": sum(looked.get(message["id"], 0) for message in turn["said"]) if looked else None,
        }
        for turn in (message["turn"] for message in said.values() if "turn" in message)
    ]


def _logged(session: Path, start: float, end: float) -> list[dict]:
    """The prompts to coding agents. One that only live telemetry saw has no words."""
    asked: dict[int, dict] = {}
    replies: list[tuple[int, str, dict]] = []
    for row in _jsonl(session / "agent" / "transcripts.jsonl"):
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        try:
            ms = _integer_ms(_ms(row["ts"]))
        except (KeyError, TypeError, ValueError):
            continue
        if _is_prompt(row.get("type"), payload):
            asked[ms] = payload
        elif row.get("type") == "agent_turn" and payload.get("role") == "assistant":
            replies.append((ms, str(payload.get("agent") or ""), payload))
    found = []
    for agent in _agents(session, start, end)[0]:
        times = sorted(agent["prompts"])
        answers: list[list[dict]] = [[] for _ in times]
        for ms, name, payload in replies:
            turn = bisect_right(times, ms) - 1
            if turn >= 0 and ms <= end and name == str(asked.get(times[turn], {}).get("agent") or ""):
                answers[turn].append(payload)
        for ms, came in zip(times, answers, strict=True):
            models = dict.fromkeys(str(reply["model"]) for reply in came if reply.get("model"))
            found.append(
                {
                    "at": ms,
                    "ai": agent["tool"],
                    "model": "; ".join(models) or "; ".join(agent["models"]),
                    "prompt": _short(str(asked.get(ms, {}).get("text") or "")),
                    "answer": _short("\n\n".join(str(reply["text"]) for reply in came if reply.get("text"))),
                }
            )
    return found


def export(root: Path, out: Path, study_id: str | None = None, pilots=()) -> tuple[int, int, list[str]]:
    """Writes the table; how many prompts and sessions it holds, and what was left out and why."""
    notes: list[str] = []
    turns, rows, sessions = turns_of(root, study_id), [], 0
    for name, folder, _, study in sorted(
        _finished(root, study_id, pilots, notes), key=lambda one: one[2]["created_unix_ms"]
    ):
        try:
            _, start, end, _ = _session_window(folder)
            found = read(folder, start, end)
        except (ValueError, OSError, KeyError) as exc:  # one damaged session doesn't stop the rest
            notes.append(f"{name}: its recording can't be read: {exc}")
            continue
        rows += [{**whose(folder, study, turns), **row} for row in found]
        sessions += bool(found)
    if not rows:
        raise ValueError("no participant sent a prompt to an AI in a finished session")
    columns = [name for name in FIELDS if name not in SOMETIMES or any(row.get(name) for row in rows)]
    write(out, columns, rows)
    return len(rows), sessions, notes


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--root", type=Path, default=Path("recordings"), help="the recordings folder (default: recordings)"
    )
    parser.add_argument("--out", type=Path, required=True, help="the CSV file to write")
    parser.add_argument("--study", help="only sessions of this StudyLoop study ID")
    parser.add_argument("--pilot", action="append", default=[], help="a pilot participant ID to leave out (repeatable)")
    args = parser.parse_args()
    if args.out.exists():
        parser.error(f"{args.out} exists; choose a new name")
    try:
        prompts, sessions, left = export(args.root, args.out, args.study, set(args.pilot))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(f"{_n(prompts, 'prompt')} from {_n(sessions, 'session')} saved to {args.out}")
    for line in grouped(left):
        print(line)
    return 0


def read(session: Path, start: float, end: float) -> list[dict]:
    """The session's prompts in the order they were sent."""
    session = Path(session)
    rows = _chats(session, start, end, _looked(session)) + _logged(session, start, end)
    return [
        {"prompt_number": number, "sent_s": round((row.pop("at") - start) / 1000, 1), **row}
        for number, row in enumerate(sorted(rows, key=lambda row: row["at"]), 1)
    ]


if __name__ == "__main__":
    raise SystemExit(main())
