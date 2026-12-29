"""The AI part of a methods draft: when the sessions ran, which AI answered in which version, and whether each
condition's AI rule was kept.

The guidelines for studies with large language models ask for the exact tool and model version and the dates of the
study (Baltes et al., 2026, arXiv:2508.15503, sections 5.2 and 5.4), because a hosted model can change while a study
runs. What the recordings cannot tell is written as [Researcher: ...], never guessed.
"""

import datetime
from pathlib import Path

from .ai_use import ai_use, planned

BALTES = "Baltes et al., arXiv:2508.15503"
STRATEGIES = {
    "itt": "intention to treat",
    "per-protocol": "per protocol",
    "as-treated": "as treated",
    "exclusion": "exclusion",
}


def record(session: Path, meta: dict, study: dict) -> dict:
    """What the AI section needs from one finished session."""
    start, end = meta["created_unix_ms"], meta["ended_unix_ms"]
    condition = study.get("condition") if isinstance(study.get("condition"), str) else ""
    return {
        "name": f"{session.parent.name}/{session.name}",
        "start": start,
        "condition": condition,
        **planned(study),
        "ai": ai_use(session, start, end),
    }


def _day(unix_ms: int) -> datetime.date:
    return datetime.datetime.fromtimestamp(unix_ms / 1000).date()


def _date(day: datetime.date) -> str:
    return f"{day.day} {day:%B %Y}"


def _dates(sessions: list[dict]) -> str:
    days = sorted(_day(s["start"]) for s in sessions)
    if days[0] == days[-1]:
        return f"on {_date(days[0])}"
    return f"from {_date(days[0])} to {_date(days[-1])}"


def _count(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _list(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _used(session: dict) -> bool:
    return bool(session["ai"]["used"] or session["ai"]["accepted"])


def _tools(sessions: list[dict]) -> list[str]:
    """One line per tool: its versions, its models with their sessions, and what the researcher still has to add."""
    tools: dict[str, list[tuple[dict, dict]]] = {}
    for session in sessions:
        for used in session["ai"]["used"]:
            tools.setdefault(used["tool"], []).append((session, used))
    lines = []
    for tool, uses in sorted(tools.items()):
        versions = sorted({version for _, use in uses for version in use["versions"]})
        models: dict[str, list[dict]] = {}
        for session, use in uses:
            for model in use["models"]:
                models.setdefault(model, []).append(session)
        line = f"- **{' '.join([tool, '/'.join(versions)]).strip()}**: "
        line += f"{_count(len(uses), 'session')}, {_count(sum(use['prompts'] for _, use in uses), 'prompt')}."
        if len(models) == 1:
            line += f" Model: {next(iter(models))}."
        elif models:
            parts = [f"{model} ({_count(len(at), 'session')}, {_dates(at)})" for model, at in sorted(models.items())]
            line += (
                f" {len(models)} models answered: {_list(parts)}. [Researcher: say whether this was planned, and "
                "whether it affects the conditions equally.]"
            )
        else:
            line += " [Researcher: name the model. The recording doesn't hold it.]"
        lines.append(line)
    accepted = [session for session in sessions if session["ai"]["accepted"]]
    if accepted:
        total = sum(len(session["ai"]["accepted"]) for session in accepted)
        lines.append(
            f"- **Inline suggestions**: {total} accepted in {_count(len(accepted), 'session')}. [Researcher: name the "
            "plugin, its version and its model.]"
        )
    return lines


def _rule(sessions: list[dict], allowed: bool) -> str | None:
    """Whether the sessions of the conditions with (or without) AI kept that rule, as far as was recorded."""
    mine = [session for session in sessions if session["allowed"] is allowed]
    if not mine:
        return None
    broke = [session["name"] for session in mine if _used(session) is not allowed]
    blind = sum(1 for session in mine if not session["ai"]["watched"])
    where, what = ("AI was allowed", "no AI use") if allowed else ("AI was not allowed", "AI use")
    text = f"In the {_count(len(mine), 'session')} where {where}, {what} was recorded in "
    text += f"{len(broke)} ({', '.join(broke)})." if broke else "none."
    if blind:
        text += f" In {blind} of them, no recorder that can see AI use was running."
    return text


def section(sessions: list[dict]) -> list[str]:
    """Markdown lines, or none for a study in which AI is neither mentioned nor recorded."""
    tools = _tools(sessions)
    rules = [text for text in (_rule(sessions, False), _rule(sessions, True)) if text]
    if not tools and not rules:
        return []
    lines = ["## AI tools", ""]
    lines += [
        f"The sessions took place {_dates(sessions)}. Reported as the guidelines for LLM studies ask ({BALTES}).",
        "",
    ]
    lines += [*tools, ""] if tools else ["No AI use was recorded.", ""]
    if rules:
        ways = sorted({STRATEGIES[s["strategy"]] for s in sessions if s["strategy"] in STRATEGIES})
        handled = f" The protocol's plan for such sessions: {_list(ways)}." if ways else ""
        lines += [" ".join(rules) + handled + " [Researcher: say how deviations were handled.]", ""]
    return lines
