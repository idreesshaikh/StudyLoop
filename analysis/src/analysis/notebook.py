"""Generate a starter notebook and data dictionary from a study dataset."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from protocol.conduct import EXAMPLE_NOTE
from protocol.design_card import design_name
from protocol.versioning import studyloop_version

import analysis.recipes  # noqa: F401 - registers the built-in recipes
from analysis.core import REGISTRY
from analysis.dataset import Dataset
from analysis.planned import planned_analyses

_COLUMN_MEANINGS: dict[str, str] = {
    "sessionId": "the session this row belongs to; joins the timeline",
    "taskId": "the protocol task assigned to this session",
    "participantId": "participant number (P01, P02, ...) in place of a name",
    "condition": "the condition this session ran under",
    "pilot": "researcher-tagged pilot session; left out of the analysis",
    "inclusionDecision": "researcher decision: include, exclude or undecided",
    "schemaVersion": "producer row schema version",
    "ts": "UTC timestamp (ISO-8601, millisecond precision)",
    "type": "event type: what the row records",
    "seq": "per-session sequence number on the producer's stream",
    "source": "what sent the row, such as studycode (StudyCode) or metrics",
    "metricId": "stable metric-row identity used for idempotent replay",
    "metricRunId": "one end-of-session metrics execution",
    "metricRunStatus": (
        "metrics execution status; degraded-sonar means SonarQube was unavailable"
    ),
    "metricRunTimestamp": "time the metrics execution was started",
    "metricSet": "protocol-selected static metric set",
    "sonarStatus": "whether the SonarQube-derived metric was available",
    "flags": "integrity flags the middleware stamped on ingest (empty = clean)",
    "value": "fatigue answer from 1 (completely fresh) to 7 (exhausted)",
    "latencyMs": "response latency in milliseconds",
    "region": "stuck prompt: code region and how long the pattern lasted (evidenceMs)",
    "charCount": "paste size in characters (content is never recorded)",
    "passed": "task-harness verdict: did the acceptance suite pass",
    "firstGreenMs": "milliseconds from session start to the first passing run",
    "responseChars": "agent response size in characters (metadata-only policy)",
    "action": "ai_suggestion: accepted or dismissed inline-suggestion action; "
    "legacy shown is a provider-query proxy",
    "visibleMs": "legacy elapsed time from an inline-provider query to a decision; "
    "not verified visibility",
    "suggestionId": "suggestion identifier within the session",
    "file": "path of the focused file (line numbers only, never text)",
    "role": "agent conversation role (user/assistant)",
    "turnIndex": "agent conversation turn position in the session",
    "level": "metric level: function_metrics, file_metrics or session (StudyGaze)",
    "durationMinutes": "minutes from the start to the end of the recording",
    "fixationMedianMs": "median fixation duration in milliseconds (I2MC)",
    "codeLineFixationPct": "percent of fixations that landed on a line of code",
    "suggestionsLookedAtPct": "percent of shown inline suggestions looked at",
    "pagePartsLookedAtPct": "percent of the parts of the opened web pages looked at",
    "pagePartsShownPct": "percent of these parts that came into view",
    "pageMinutes": "minutes of fixations on the study's web pages",
    "aiPrompts": "prompts sent on AI chat pages or to coding agents, each once",
    "aiMinutes": "minutes with an AI chat page in front",
    "gazeLossPct": "percent of gaze samples without a usable eye position",
    "gazeLossAtDeskPct": "the same without the minutes in which nobody was there",
    "place": "where it took place",
    "language": "the language of its questionnaires, where the study has several",
    "calibrationAccuracyDeg": "gaze error after the calibration, in degrees "
    "(mean of both eyes)",
    "validationAccuracyDeg": "the same after the recording",
    "accuracyChecks": "times the gaze error was measured during the recording",
    "accuracyCheckMaxDeg": "the largest error such a check found, in degrees",
    "maxAccuracyDeg": "the gaze error the study accepts, in degrees",
    "maxDataLossPct": "the lost gaze samples the study accepts, in percent",
    "fixations": "fixations found (I2MC)",
    "fixationTimePct": "time spent in fixations, in percent of the recording",
    "agentRows": "messages and tool uses of coding agents that were recorded",
    "protocolVersion": "format version of the study file StudyGaze was given",
    "recovered": "true if the recording was interrupted and saved afterwards",
}

# The payload of a survey_response or pre_task_covariate event.
_ANSWER_MEANINGS = {
    "instrumentId": "the questionnaire answered",
    "instrumentVersion": "its version in the protocol",
    "instrumentHash": "SHA-256 of its wording and scales",
    "timing": "when it was asked: before or after a session, once or each time, "
    "or after each picture",
    "language": "the language it was asked in",
    "responses": "the answer to each item, by the item's id",
    "score": "its score by the rule in the protocol",
    "scores": "each of its scores by the rules in the protocol",
    "checksMissed": "attention checks answered wrongly or left out",
    "order": "its questions in the random order they came in",
    "msToComplete": "milliseconds taken to answer it",
}


def _cell_id(cell_type: str, source: str, index: int) -> str:
    """A short, stable cell id."""
    digest = hashlib.sha256(f"{index}:{cell_type}:{source}".encode()).hexdigest()
    return digest[:8]


def _markdown_cell(source: str, index: int) -> dict:
    return {
        "cell_type": "markdown",
        "id": _cell_id("markdown", source, index),
        "metadata": {},
        "source": source,
    }


def _code_cell(source: str, index: int) -> dict:
    return {
        "cell_type": "code",
        "id": _cell_id("code", source, index),
        "metadata": {},
        # None, not omitted: a code cell that has never run reports no execution count,
        # and nbformat requires the key to be present even when its value is null.
        "execution_count": None,
        "source": source,
        "outputs": [],
    }


def _event_payload_keys(dataset: Dataset) -> dict[str, list[str]]:
    """Per event type, the payload keys actually present in the data."""
    out: dict[str, list[str]] = {}
    for row in dataset.rows:
        if row.get("source") == "metrics":
            continue
        keys = {k for k in (row.get("payload") or {}) if k != "timestamp"}
        if keys:
            out.setdefault(row.get("type", ""), set()).update(keys)
    return {t: sorted(ks) for t, ks in sorted(out.items()) if t}


def _dictionary_rows(dataset: Dataset) -> list[tuple[str, str, str]]:
    """
    ``(column, dtype, meaning)`` rows: stamped columns first, then the per-type payload
    keys, then metric columns.
    """
    rows: list[tuple[str, str, str]] = []
    events = dataset.events
    fixed = [c for c in events.columns if c != "payload"]
    fixed.extend(
        c
        for c in ("pilot", "inclusionDecision")
        if c not in fixed and any(c in r for r in dataset.rows)
    )
    for column in fixed:
        dtype = (
            str(events[column].dtype)
            if not events.empty and column in events
            else "object"
        )
        meaning = _COLUMN_MEANINGS.get(column, "event-row attribute stamped at ingest")
        rows.append((column, dtype, meaning))
    for type_, keys in _event_payload_keys(dataset).items():
        for key in keys:
            if key == "synthetic":
                rows.append(
                    (
                        f"payload.{key}",
                        "bool",
                        f"simulated {type_} event; not participant data",
                    )
                )
            else:
                asked = type_ in {"survey_response", "pre_task_covariate"}
                meaning = _ANSWER_MEANINGS.get(key) if asked else None
                rows.append(
                    (
                        f"payload.{key}",
                        "any",
                        meaning or f"payload key on {type_} events",
                    )
                )
    if any(
        r.get("source") == "metrics" and "synthetic" in (r.get("payload") or {})
        for r in dataset.rows
    ):
        rows.append(("synthetic", "bool", "simulated metric row; not participant data"))
    # Sorted, never the set's raw iteration order: metric_columns is a set, and set
    # iteration order is per-process hash-randomized  -  an unsorted pass would make the
    # dictionary (and with it every cell id, which is content-derived) drift between
    # runs of the same pipeline.
    metrics = dataset.metrics
    code = metrics[metrics["level"] != "session"]
    for column in sorted(dataset.metric_columns):
        fallback = (
            "static code metric over the workspace"
            if code[column].notna().any()
            else "one value per session, from StudyGaze"
        )
        rows.append(
            (
                column,
                "numeric",
                _COLUMN_MEANINGS.get(column, fallback),
            )
        )
    return list(dict.fromkeys(rows))  # two kinds of event can hold the same key


def data_dictionary_markdown(dataset: Dataset) -> str:
    """The data dictionary as a Markdown table (standalone artifact)."""
    rows = _dictionary_rows(dataset)
    lines = [
        "## Data dictionary",
        "",
        "Every column in the exported dataset, one row each. A payload key "
        "is documented only if events of that type actually appear in the "
        "data.",
        "",
        "| Column | Type | Meaning |",
        "| --- | --- | --- |",
    ]
    lines += [f"| `{c}` | {d} | {m} |" for c, d, m in rows]
    lines.append("")
    return "\n".join(lines)


def _provenance_markdown(protocol: dict, dataset: Dataset, study_id: str) -> str:
    study = protocol.get("study") or {}
    participants = protocol.get("participants") or {}
    plan = protocol.get("analysisPlan") or []
    recipe_ids = sorted({rid for entry in plan for rid in entry.get("recipes", [])})
    lines = [
        f"# {study.get('title', study_id)}: starter notebook",
        "",
        *([f"**{EXAMPLE_NOTE}**", ""] if dataset.simulated else []),
        "Run every cell to see the planned results and figures, then add your own "
        "analysis at the end. To open the notebook, install "
        "[uv](https://docs.astral.sh/uv/getting-started/installation/) and run this in "
        "its folder:",
        "",
        "```bash",
        f"uvx --python 3.12 --with studyloop=={studyloop_version()} \\",
        "  --from jupyterlab jupyter-lab notebook.ipynb",
        "```",
        "",
        "## The study",
        "",
        f"- Study: `{study_id}`  ",
        f"- Protocol version: {protocol.get('protocolVersion', '?')}  ",
        f"- Conditions: {', '.join(protocol.get('conditions') or [])}  ",
        f"- Design: {design_name(protocol)}  ",
        f"- Planned participants: {participants.get('planned', '?')}  ",
        f"- Dataset rows: {len(dataset.analysis_rows)} analysed of "
        f"{len(dataset.rows)} exported "
        f"({len(dataset.events)} events, "
        f"{len(dataset.metrics)} metric rows)  ",
        f"- Sessions analysed: {len({r['sessionId'] for r in dataset.analysis_rows})} "
        f"of {len({r['sessionId'] for r in dataset.rows})}; "
        f"left out of the analysis: {len(dataset.exclusions)}  ",
        f"- Planned recipes: {', '.join(recipe_ids) or 'none'}",
        "",
    ]
    return "\n".join(lines)


def _recipe_cells(
    dataset: Dataset, entry: dict, planned: list[dict], cells: list[dict]
) -> None:
    """Append this entry's per-recipe markdown + import cells onto ``cells``."""
    for rid in entry.get("recipes", []):
        rec = REGISTRY.get(rid)
        module = rid.replace("-", "_")
        importable = module
        extra = ""
        if rec is None:
            importable = ""
            extra = "\n\n**Not registered.** Check `analysis list`."
        else:
            missing = rec.requires.missing(dataset)
            if not dataset.analysis_rows:
                extra = "\n\nNo session to analyse yet."
            elif missing:
                extra = (
                    "\n\n**Missing from this dataset:** "
                    + ", ".join(missing)
                    + ". The recipe will not run until these arrive."
                )
        text = f"### {rec.title if rec else f'`{rid}`'}{extra}"
        if rec is not None:
            rows = [r for r in planned if (r["rq"], r["recipe"]) == (entry["rq"], rid)]
            for row in rows:
                of = f" of {', '.join(row['outcomes'])}" if len(rows) > 1 else ""
                text += f"\n\nTest{of}: {row['test']}. Effect size: {row['effect']}."
        cells.append(_markdown_cell(text + "\n", len(cells)))
        if importable:
            source = (
                f"from analysis.recipes import {module}\n"
                f"\n"
                f"result = {module}.run(dataset)\n"
                f"print(result.summary)\n"
            )
        else:
            source = f"# {rid} is not registered; see `analysis list`.\n"
        cells.append(_code_cell(source, len(cells)))


def build_notebook(
    protocol: dict, dataset: Dataset, study_id: str, data: str = "dataset.json"
) -> dict:
    """The starter notebook as an ``.ipynb`` document (JSON, nbformat 4).

    ``data`` is the file it reads, from the folder it stands in."""
    plan = protocol.get("analysisPlan") or []
    planned = planned_analyses(protocol)
    rq_text = {
        rq.get("id"): rq.get("text", "")
        for rq in protocol.get("researchQuestions") or []
    }

    cells: list[dict] = []
    cells.append(
        _markdown_cell(_provenance_markdown(protocol, dataset, study_id), len(cells))
    )
    cells.append(_markdown_cell(data_dictionary_markdown(dataset), len(cells)))
    cells.append(
        _code_cell(
            "from analysis.dataset import Dataset\n"
            "\n"
            f"# {data} comes with this notebook. For newer data, use\n"
            '# Dataset.fetch("<your StudyLoop server URL>", "' + study_id + '").\n'
            f'dataset = Dataset.from_json("{data}")\n'
            "# The protocol applied when this notebook was made: scoring and tests.\n"
            f"protocol = {protocol!r}\n"
            "dataset.meta.update(protocol=protocol, "
            'control_conditions=protocol.get("controlConditions", []))\n',
            len(cells),
        )
    )
    cells.append(
        _markdown_cell(
            "## Session timeline\n"
            "\n"
            "One glance at what a session records: every event on a shared "
            "timeline, a lane per event type, minutes from the session's "
            "first event. Open diamonds mark rows the middleware flagged at "
            "ingest (integrity marks).\n",
            len(cells),
        )
    )
    cells.append(
        _code_cell(
            "from analysis import figures\n"
            "\n"
            "# The first analysed session; loop over analysis_rows for all of them:\n"
            "# for sid in sorted({r['sessionId'] for r in dataset.analysis_rows}):\n"
            "if dataset.analysis_rows:\n"
            "    session_id = dataset.analysis_rows[0]['sessionId']\n"
            "    fig = figures.session_timeline(dataset, session_id)\n"
            '    fig.savefig(f"session-timeline-{session_id}.png", dpi=150)\n'
            "else:\n"
            '    print("No analysable sessions yet.")\n',
            len(cells),
        )
    )
    for entry in plan:
        rq = entry.get("rq", "")
        cells.append(_markdown_cell(f"## {rq}: {rq_text.get(rq, '')}\n", len(cells)))
        _recipe_cells(dataset, entry, planned, cells)
    cells.append(_markdown_cell("## Your analysis starts here\n", len(cells)))
    cells.append(_code_cell("# Your analysis starts here.\n", len(cells)))
    return {
        "cells": cells,
        "metadata": {
            "kernelspec": {
                "display_name": "Python 3",
                "language": "python",
                "name": "python3",
            },
            "language_info": {"name": "python", "version": "3.12"},
        },
        "nbformat": 4,
        "nbformat_minor": 5,
    }


def write_notebook(
    protocol: dict, dataset: Dataset, study_id: str, out_dir: Path
) -> tuple[Path, Path]:
    """Write ``notebook.ipynb`` and ``data-dictionary.md``; returns both paths."""
    out_dir.mkdir(parents=True, exist_ok=True)
    nb_path = out_dir / "notebook.ipynb"
    nb_path.write_text(
        json.dumps(build_notebook(protocol, dataset, study_id), indent=1) + "\n"
    )
    dd_path = out_dir / "data-dictionary.md"
    dd_path.write_text(
        "# " + study_id + ": data dictionary\n\n" + data_dictionary_markdown(dataset)
    )
    return nb_path, dd_path
