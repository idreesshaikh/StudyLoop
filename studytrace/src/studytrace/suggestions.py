"""Inline suggestions (the grey text GitHub Copilot and other plugins put in IntelliJ's editor) from
``suggestions.jsonl``: one row per suggestion shown, with how long it was visible, how it ended and whether the
participant looked at it, measured as Alakmeh, D'Angelo and Fritz (2026) measured Copilot's suggestions in VS Code."""

from __future__ import annotations

import bisect
import json
import math
from pathlib import Path

from .codegrits_control import SUGGESTION_EVENTS

CITATION = (
    "Alakmeh, D'Angelo and Fritz (2026), An Eye for AI: Eye-Tracking the Micro-Interruptions of GenAI Code "
    "Suggestions, ICSE, doi:10.1145/3744916.3773132"
)
MIN_VISIBLE_MS = 250  # shorter ones they left out as incidental
PAD_LINES = (2, 1)  # their area around a suggestion: two line heights left and right, one above and below

# IntelliJ's reasons for hiding a suggestion (InlineCompletionUsageTracker.ShownEvents.FinishType), as its 2026.1
# bytecode raises them: SELECTED when it was inserted (Tab), TYPED when the participant's typing left none of it to show,
# ESCAPE_PRESSED and MOUSE_PRESSED (a click in the editor) when they dismissed it, INVALIDATED when they typed something
# else, BACKSPACE_PRESSED when they deleted, CARET_CHANGED and DOCUMENT_CHANGED when the caret or the document changed
# under it, and the rest (EDITOR_REMOVED, EMPTY, ERROR, OTHER; it raises neither FOCUS_LOST nor KEY_PRESSED) when it
# ended for no act of theirs.
OUTCOMES = {
    "SELECTED": "accepted",
    "TYPED": "typed_out",
    "ESCAPE_PRESSED": "rejected_active",
    "MOUSE_PRESSED": "rejected_active",
    "INVALIDATED": "rejected_passive",
    "BACKSPACE_PRESSED": "rejected_passive",
    "CARET_CHANGED": "rejected_passive",
    "DOCUMENT_CHANGED": "rejected_passive",
}
# A suggestion taken a word or a line at a time (InlineCompletionEvent.InsertNextWord, InsertNextLine) changes without
# an insert; once the last part is taken IntelliJ hides it as TYPED. That is "accepted_in_parts", as typing is not.
PARTIAL = ("InsertNextWord", "InsertNextLine")
# Copilot's next suggestion (Alt+]; CopilotInlineCompletionEvent.Cycling, 1.16.1) restarts its provider the first time:
# IntelliJ hides the suggestion as INVALIDATED and asks again. A show right after such a request goes on with the
# suggestion as another variant, as later presses do (VariantSwitched).
CYCLING = "Cycling"
FIELDS = (
    "suggestion",
    "plugin",
    "shown_unix_ms",
    "hidden_unix_ms",
    "visible_ms",
    "chars",
    "lines",
    "switches",
    "changes",
    "inserts",
    "partial_accepts",
    "reason",
    "outcome",
    "fixated_pct",
    "fixations",
    "dwell_ms",
    "first_fixation_ms",
    "looked_at",
)


def read(path: Path) -> list[dict]:
    """``suggestions.jsonl``'s rows in the order written: the bridge's events (``event``), and the logger's
    ``listening``, ``restarted``, ``dropped`` (a number, or null when not known) and ``rejected`` rows. Rows without a
    time or of no known kind are left out, and an event numbered no later than one before it from the same bridge (one
    written twice); a linked file is not read."""
    if path.is_symlink() or not path.is_file():
        return []
    kept = []
    last = 0  # the last event's number, since the bridge last restarted
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict) or not _int(row.get("unix_ms")):
                continue
            if row.get("event") in SUGGESTION_EVENTS:
                if _int(row.get("seq")):
                    if row["seq"] <= last:
                        continue
                    last = row["seq"]
                kept.append(row)
            elif isinstance(row.get("listening"), bool) or row.get("restarted"):
                last = 0 if row.get("restarted") else last
                kept.append(row)
            elif _int(row.get("dropped")) or ("dropped" in row and row["dropped"] is None) or _int(row.get("rejected")):
                kept.append(row)
    return kept


def episodes(rows: list[dict]) -> list[dict]:
    """One suggestion per ``show`` until its ``hide``, in each editor apart (one can stay pending in an editor left for
    another): who made it, when it was shown and hidden, how it ended, its size (the largest drawn before it first
    changed), and where it was drawn (``drawn``: ``(unix_ms, boxes, screen, line_height)``, newest last). The bridge
    records one show per suggestion (its next parts and other variants are drawn, not shown), so a show while one shows
    in that editor says the first one's end was lost; a hide with no show before it (shown before the log began) is
    left out. Changes the participant typed (``changes``) and parts taken (``partial_accepts``) are counted
    apart, switches only when they chose another variant. The bridge keeps its events while it does not answer, so a
    suggestion goes on across that; one whose end was not seen, because the session ended first, IntelliJ restarted, or
    the bridge lost events or sent some of the wrong shape while it showed, has no ``hidden_unix_ms`` and the outcome
    ``unknown``."""
    found: list[dict] = []
    showing: dict[int, dict] = {}  # by editor
    held: dict[int, tuple[dict, int, str]] = {}  # hidden as INVALIDATED: Copilot may be cycling to its next one
    plugin: dict[int, str] = {}
    cycling: dict[int, bool] = {}  # the editor's last request was Copilot's next suggestion

    def finish(episode: dict, at: int | None, reason: str) -> None:
        episode["hidden_unix_ms"], episode["reason"] = at, reason
        if at is None:
            episode["outcome"] = "unknown"
        elif reason == "TYPED" and episode.pop("last_change", "") in PARTIAL:
            episode["outcome"] = "accepted_in_parts"
        else:
            episode["outcome"] = OUTCOMES.get(reason, "ended")
        episode.pop("last_change", None)
        found.append(episode)

    def release(editor: int) -> None:
        if editor in held:
            finish(*held.pop(editor))

    for row in rows:
        kind, at, editor = row.get("event"), row["unix_ms"], row.get("editor", 0)
        if kind is None:
            if row.get("restarted") or "dropped" in row or row.get("rejected"):
                for key in list(held):
                    release(key)
                for key in list(showing):
                    finish(showing.pop(key), None, "")
            continue
        if editor in held and not (kind == "request" and row.get("trigger") == CYCLING):
            if kind == "show" and cycling.get(editor):
                episode = held.pop(editor)[0]
                episode["switches"] += 1
                showing[editor], cycling[editor] = episode, False
                continue
            release(editor)
        current = showing.get(editor)
        if kind == "request":
            plugin[editor], cycling[editor] = row["plugin"], row.get("trigger") == CYCLING
        elif kind == "show":
            cycling[editor] = False
            if current is not None:  # the bridge records one show per suggestion: this one's hide was lost
                finish(showing.pop(editor), None, "")
            showing[editor] = {
                "plugin": row["plugin"] or plugin.get(editor, ""),
                "shown_unix_ms": at,
                "chars": None,
                "lines": None,
                "switches": 0,
                "changes": 0,
                "inserts": 0,
                "partial_accepts": 0,
                "drawn": [],
            }
        elif current is None:
            continue
        elif kind == "drawn":
            current["drawn"].append((at, row["boxes"], row["screen"], row["line_height"]))
            if not current["changes"] and not current["partial_accepts"]:  # all of it, drawn in parts
                current["chars"] = max(current["chars"] or 0, row["chars"])
                current["lines"] = max(current["lines"] or 0, row["lines"])
        elif kind == "switch":
            current["switches"] += 1
        elif kind == "change":
            key = "partial_accepts" if row.get("trigger") in PARTIAL else "changes"
            current[key] += 1
            current["last_change"] = row.get("trigger", "")
        elif kind == "insert":
            current["inserts"] += 1
        elif kind == "hide":
            del showing[editor]
            if row["reason"] == "INVALIDATED":  # nothing of it shows until it goes on or ends
                last = current["drawn"][-1] if current["drawn"] else None
                if last:
                    current["drawn"].append((at, [], last[2], last[3]))
                held[editor] = (current, at, row["reason"])
            else:
                finish(current, at, row["reason"])
    for key in list(held):
        release(key)
    for key in list(showing):
        finish(showing.pop(key), None, "")
    found.sort(key=lambda episode: episode["shown_unix_ms"])
    return found


def measure(found: list[dict], fixations: list[dict], on_ide: list[bool]) -> list[dict]:
    """Each suggestion's row for ``derived/suggestions.csv``, from the fixations (``start_unix_ms``, ``end_unix_ms``,
    ``x_norm``, ``y_norm`` on the display the suggestion was drawn on, oldest first) and whether IntelliJ's window was
    on top under each (``on_ide``). A fixation counts for a suggestion when its centre was in the area around where the
    suggestion was last drawn before the fixation began (``PAD_LINES``) while the suggestion showed and IntelliJ was on
    top there, and not on something IntelliJ showed over the editor (``ide_area`` a popup, the completion list, a tool
    window: only ``editor``, a suggestion's area, or unknown count); its time counts only while the suggestion showed,
    and it is given the suggestion's number (``suggestion``). ``fixated_pct`` is the share of that time covered by any fixation, so a low one says the tracker
    lost the eyes. ``looked_at`` is ``yes`` or ``no``, or empty when that cannot be told: no end seen, never drawn where
    it could be seen, or no fixation anywhere while it showed."""
    ends = [fixation["end_unix_ms"] for fixation in fixations]
    rows = []
    for number, episode in enumerate(found, start=1):
        shown, hidden = episode["shown_unix_ms"], episode["hidden_unix_ms"]
        row = {key: episode.get(key) for key in FIELDS}  # the columns' order; those measured below are None until then
        row.update(suggestion=number, visible_ms=None if hidden is None else hidden - shown, looked_at="")
        if hidden is not None:
            covered, on, dwell, first = 0.0, 0, 0.0, None
            i = bisect.bisect_right(ends, shown)  # the first fixation still going on when it was shown
            while i < len(fixations) and fixations[i]["start_unix_ms"] < hidden:
                fixation, front = fixations[i], on_ide[i]
                i += 1
                start, end = max(fixation["start_unix_ms"], shown), min(fixation["end_unix_ms"], hidden)
                if end <= start:
                    continue
                covered += end - start
                over = _on_editor(fixation.get("ide_area"))
                if front and over and _within(episode["drawn"], start, fixation["x_norm"], fixation["y_norm"]):
                    on, dwell = on + 1, dwell + end - start
                    first = start - shown if first is None else first
                    fixation["suggestion"] = number
            row["fixated_pct"] = round(100 * covered / (hidden - shown), 1) if hidden > shown else None
            row.update(fixations=on, dwell_ms=round(dwell), first_fixation_ms=None if first is None else round(first))
            seen = any(boxes for _, boxes, _, _ in episode["drawn"])
            row["looked_at"] = ("yes" if on else "no") if seen and covered else ""
        rows.append(row)
    return rows


def summary(rows: list[dict], logged: list[dict]) -> dict:
    """The session's suggestions as Alakmeh et al. reported theirs: of those visible at least ``MIN_VISIBLE_MS``, how
    many were looked at, and how those ended; with each plugin's apart when more than one made them (IntelliJ's own
    full-line completion shows grey text too), and the events the bridge lost or sent in the wrong shape (``logged``:
    ``suggestions.jsonl``'s rows)."""
    plugins: dict[str, int] = {}
    for row in rows:
        plugins[row["plugin"]] = plugins.get(row["plugin"], 0) + 1
    lost = [row["dropped"] for row in logged if "dropped" in row]
    found = {
        "source": "suggestions.jsonl (IntelliJ's inline-completion events, from the StudyTrace bridge)",
        "rule": (
            f"one per suggestion shown in an editor, until IntelliJ hid it; looked at when a fixation's centre fell "
            f"within {PAD_LINES[0]} line heights left or right of where it was drawn, or {PAD_LINES[1]} above or "
            f"below, while it showed, IntelliJ's window was on top there and nothing IntelliJ showed covered the editor "
            f"there; those visible under {MIN_VISIBLE_MS} ms are left out"
        ),
        "citation": CITATION,
        "plugins": dict(sorted(plugins.items(), key=lambda item: (-item[1], item[0]))),
        **_figures(rows),
        "events_lost": sum(n for n in lost if n is not None),
        "events_lost_uncounted": sum(n is None for n in lost),
        "events_rejected": sum(row.get("rejected", 0) for row in logged),
    }
    if len(plugins) > 1:
        found["by_plugin"] = {name: _figures([r for r in rows if r["plugin"] == name]) for name in found["plugins"]}
    return found


def _figures(rows: list[dict]) -> dict:
    visible = [row for row in rows if row["visible_ms"] is not None and row["visible_ms"] >= MIN_VISIBLE_MS]
    looked = [row for row in visible if row["looked_at"] == "yes"]
    outcomes: dict[str, int] = {}
    for row in looked:
        outcomes[row["outcome"]] = outcomes.get(row["outcome"], 0) + 1
    return {
        "shown": len(rows),
        "visible": len(visible),
        "looked_at": len(looked),
        "not_looked_at": sum(row["looked_at"] == "no" for row in visible),
        "unknown": sum(row["looked_at"] == "" for row in visible),
        "outcomes_looked_at": dict(sorted(outcomes.items(), key=lambda item: (-item[1], item[0]))),
        "median_visible_ms": _median([row["visible_ms"] for row in visible]),
        "median_dwell_ms": _median([row["dwell_ms"] for row in looked]),
    }


def _on_editor(area) -> bool:
    """Whether a fixation's IntelliJ area lets it count for a suggestion: the editor, a suggestion, or not known."""
    return area in (None, "", "unknown", "editor") or str(area).startswith("suggestion")


def _within(drawn: list, at: float, x_norm: float, y_norm: float) -> bool:
    """Whether the point is in the padded area around the suggestion as last drawn at or before ``at`` (or as first
    drawn, for a fixation that began before the bridge measured it)."""
    if not drawn or not (math.isfinite(x_norm) and math.isfinite(y_norm)):
        return False
    last = drawn[0]
    for entry in drawn:
        if entry[0] > at:
            break
        last = entry
    _, boxes, (sx, sy, sw, sh), line = last
    x, y = sx + x_norm * sw, sy + y_norm * sh
    px, py = PAD_LINES[0] * line, PAD_LINES[1] * line
    return any(bx - px <= x < bx + bw + px and by - py <= y < by + bh + py for bx, by, bw, bh in boxes)


def _median(values: list) -> int | None:
    values = sorted(v for v in values if v is not None)
    if not values:
        return None
    middle = len(values) // 2
    return round(values[middle] if len(values) % 2 else (values[middle - 1] + values[middle]) / 2)


def _int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)
