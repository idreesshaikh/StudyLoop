"""Plan-driven analysis runner."""

from __future__ import annotations

import json
import os
import sys
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd
from matplotlib import rc_context
from protocol.conduct import (
    EXAMPLE_NOTE,
    ai_use_markdown,
    concerns_ai,
    count,
    flow_markdown,
    versions_markdown,
)
from protocol.design_card import measure_name
from protocol.measures import RELATIONS

from analysis.core import REGISTRY, PlanCheck, RecipeResult, validate_plan
from analysis.dataset import Dataset
from analysis.planned import answering, planned_analyses
from analysis.recipes._common import SHARED_METHODS
from analysis.results import COLUMNS, result_rows


@dataclass
class RunOutcome:
    """What one `analysis run` produced."""

    study_id: str
    out_dir: Path
    executed: list[str] = field(default_factory=list)
    failed_validation: list[PlanCheck] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)
    excluded_sessions: dict[str, list[str]] = field(default_factory=dict)
    sessions_total: int = 0
    participants: int = 0

    @property
    def ok(self) -> bool:
        return not self.failed_validation and not self.errors


def _write_recipe_output(
    out: Path, rid: str, result: RecipeResult
) -> tuple[list[str], list[str]]:
    """Write one recipe's tables/figures/summary; returns their filenames."""
    rdir = out / rid
    rdir.mkdir(parents=True, exist_ok=True)
    tables = []
    for name, df in result.tables.items():
        df.to_csv(rdir / f"{name}.csv", index=False)
        tables.append(f"{name}.csv")
    figures = []
    for name, fig in result.figures.items():
        for ext in ("png", "svg"):
            with rc_context({"svg.hashsalt": "studyloop-analysis"}):
                fig.savefig(
                    rdir / f"{name}.{ext}",
                    dpi=150,
                    facecolor=fig.get_facecolor(),
                    bbox_inches="tight",
                    metadata={"Date": None} if ext == "svg" else None,
                )
        figures.append(f"{name}.png")
        plt.close(fig)
    (rdir / "summary.md").write_text(
        f"# {rid}\n\n{result.summary}\n\n## Methods\n\n{result.methods}\n\n"
        "## Files\n\n"
        + "".join(f"- `{t}`\n" for t in tables)
        + "".join(f"- `{f}` (+ .svg)\n" for f in figures)
    )
    return tables, figures


def _record_runs(server: str, study_id: str, runs: list[dict]) -> bool:
    """Best-effort: tell the middleware which recipes ran."""
    try:
        for run in runs:
            req = urllib.request.Request(
                f"{server.rstrip('/')}/studies/{study_id}/recipe-runs",
                data=json.dumps(run).encode(),
                headers={
                    "content-type": "application/json",
                    **(
                        {"Authorization": f"Bearer {token}"}
                        if (token := os.environ.get("MIDDLEWARE_TOKEN"))
                        else {}
                    ),
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5):
                pass
        return True
    except OSError:
        return False


def run_plan(
    protocol: dict,
    dataset: Dataset,
    study_id: str,
    out_root: Path = Path("results"),
    server: str | None = None,
) -> RunOutcome:
    """
    Validate the protocol's analysis plan against the dataset, run every satisfiable
    recipe once, and stitch the per-RQ report.
    """
    audit_dataset = dataset
    excluded_sessions = dict(audit_dataset.exclusions)
    sessions_total = len({r["sessionId"] for r in audit_dataset.rows})
    dataset = Dataset(
        audit_dataset.analysis_rows,
        study_id=audit_dataset.study_id,
        meta=dict(audit_dataset.meta),
    )
    conduct = audit_dataset.conduct
    plan = protocol.get("analysisPlan", [])
    checks = validate_plan(plan, dataset)
    outcome = RunOutcome(
        study_id=study_id,
        out_dir=out_root / study_id,
        excluded_sessions=excluded_sessions,
        sessions_total=sessions_total,
        participants=len({row["participantId"] for row in dataset.rows}),
    )
    outcome.out_dir.mkdir(parents=True, exist_ok=True)

    print(f"plan validation ({len(checks)} entries):")
    for c in checks:
        marker = "ok " if c.ok else "FAIL"
        print(f"  [{marker}] {c.describe()}")
        if not c.ok:
            outcome.failed_validation.append(c)

    runnable = []
    seen = set()
    for c in checks:
        if c.ok and c.recipe_id not in seen:
            seen.add(c.recipe_id)
            runnable.append(REGISTRY[c.recipe_id])

    results: dict[str, RecipeResult] = {}
    outputs: dict[str, tuple[list[str], list[str]]] = {}
    base_meta = dict(dataset.meta)
    planned_meta = {
        **base_meta,
        "protocol": protocol,
        "control_conditions": protocol.get("controlConditions", []),
    }
    for rec in runnable:
        print(f"running {rec.id} ...", flush=True)
        try:
            dataset.meta = dict(planned_meta)
            if rec.id == "control_arm_audit":
                audit_copy = Dataset(
                    audit_dataset.rows,
                    study_id=dataset.study_id,
                    meta=dict(dataset.meta),
                )
                result = rec.run(audit_copy)
            else:
                result = rec.run(dataset)
        except Exception as exc:  # noqa: BLE001 - recorded in outcome.errors below
            outcome.errors[rec.id] = f"{type(exc).__name__}: {exc}"
            print(f"  ERROR {rec.id}: {outcome.errors[rec.id]}", file=sys.stderr)
            continue
        results[rec.id] = result
        outputs[rec.id] = _write_recipe_output(outcome.out_dir, rec.id, result)
        outcome.executed.append(rec.id)

    dataset.meta = base_meta
    pd.DataFrame(
        [
            row
            for planned in planned_analyses(protocol)
            for row in result_rows(
                planned,
                results.get(planned["recipe"]),
                protocol,
                _why_not_run(outcome, planned["recipe"]),
            )
        ],
        columns=COLUMNS,
    ).to_csv(outcome.out_dir / "results.csv", index=False)
    _write_report(outcome, protocol, results, outputs, conduct, dataset.simulated)

    if server:
        runs = [
            {
                "recipeId": rid,
                "status": "ok",
                "answers": list(REGISTRY[rid].answers),
            }
            for rid in outcome.executed
        ]
        recorded = _record_runs(server, study_id, runs)
        print(
            "recipe runs recorded to middleware"
            if recorded
            else "middleware unreachable - recipe runs not recorded "
            "(report is complete)"
        )
    return outcome


def _why_not_run(outcome: RunOutcome, rid: str) -> str:
    check = next((c for c in outcome.failed_validation if c.recipe_id == rid), None)
    return check.describe() if check else outcome.errors.get(rid, "")


@dataclass(frozen=True)
class _Section:
    """What the report says about one measure, or about a recipe that has none."""

    place: tuple[bool, int]
    title: str
    text: str
    figures: tuple[str, ...]


def _sections(
    entry: dict,
    protocol: dict,
    results: dict[str, RecipeResult],
    outputs: dict[str, tuple[list[str], list[str]]],
    outcome: RunOutcome,
) -> list[_Section]:
    """A question's sections: relations first, then the main measure, then the others
    as declared."""
    order = [m["id"] for m in protocol.get("measures") or []]
    main = protocol.get("mainMeasure")
    order.sort(key=lambda ident: ident != main)

    def place(rid: str, idents: list[str]) -> tuple[bool, int]:
        at = min((order.index(i) for i in idents if i in order), default=len(order))
        return rid != RELATIONS, at

    found = []
    for rid in entry.get("recipes", []):
        measures = {m["id"]: m for m in answering(protocol, entry["rq"], rid)}
        result = results.get(rid)
        if result and result.parts:
            found += [
                _Section(
                    place(rid, [part.measure]),
                    part.name,
                    part.text,
                    (f"{rid}/{part.figure}.png",) if part.figure else (),
                )
                for part in result.parts
                if part.measure is None or part.measure in measures
            ]
            continue
        names = ", ".join(measure_name(measure) for measure in measures.values())
        if rid == RELATIONS or not names:
            names = (REGISTRY[rid].title if rid in REGISTRY else "") or rid
        text = (
            result.summary if result else f"**Not run.** {_why_not_run(outcome, rid)}"
        )
        figures = tuple(f"{rid}/{name}" for name in outputs[rid][1]) if result else ()
        found.append(_Section(place(rid, list(measures)), names, text, figures))
    return sorted(found, key=lambda section: section.place)


def _write_report(
    outcome: RunOutcome,
    protocol: dict,
    results: dict[str, RecipeResult],
    outputs: dict[str, tuple[list[str], list[str]]],
    conduct: dict | None = None,
    simulated: bool = False,
) -> None:
    """report.md: what each question found, measure by measure, and how."""
    rq_text = {
        rq["id"]: rq.get("text", "") for rq in protocol.get("researchQuestions", [])
    }
    title = (protocol.get("study") or {}).get("title")
    planned = (protocol.get("participants") or {}).get("planned")
    lines = [
        f"# {title or outcome.study_id}: analysis report",
        "",
        *([f"**{EXAMPLE_NOTE}**", ""] if simulated else []),
        "## Sessions in this analysis",
        "",
        f"Analysed: {outcome.sessions_total - len(outcome.excluded_sessions)} of "
        f"{outcome.sessions_total} sessions. They come from "
        f"{count(outcome.participants, 'participant')}"
        + (f"; the protocol plans {planned}." if planned else "."),
        "",
    ]
    if outcome.excluded_sessions:
        lines += ["Left out of every analysis:", ""]
        for sid, why in outcome.excluded_sessions.items():
            lines.append(f"- `{sid}`: {', '.join(why)}")
        lines.append("")
    else:
        lines += ["No session was left out by a pilot mark or a decision.", ""]
    if conduct:
        lines += ["## Participant flow", "", *flow_markdown(conduct)]
        if concerns_ai(protocol, conduct):
            lines += ["## AI use", "", *ai_use_markdown(conduct)]
        lines += ["## Protocol versions", "", *versions_markdown(conduct)]
    if outcome.failed_validation or outcome.errors:
        lines += ["## Analyses that did not run", ""]
        for c in outcome.failed_validation:
            lines.append(f"- **{c.describe()}**")
        for rid, err in outcome.errors.items():
            lines.append(f"- **{rid}: recipe raised {err}**")
        lines += [
            "",
            "A missing event type at this stage is a fault of the recording or of the "
            "protocol. Fix it *before* data collection ends.",
            "",
        ]
    ident = protocol.get("mainMeasure")
    main = next((m for m in protocol.get("measures") or [] if m["id"] == ident), None)
    if main:
        said = f"The conclusion rests on the main measure ({measure_name(main)})."
        lines += [said, ""]
    for entry in protocol.get("analysisPlan", []):
        rq = entry["rq"]
        lines += [f"## {rq}", ""]
        if rq_text.get(rq):
            lines += [f"> {rq_text[rq]}", ""]
        for section in _sections(entry, protocol, results, outputs, outcome):
            lines += [f"### {section.title}", "", section.text, ""]
            for path in section.figures:
                lines += [f"![{section.title}]({path})", ""]
    lines += [
        "## Methods and tables",
        "",
        "Every test in one table: [`results.csv`](results.csv).",
        "",
    ]
    shared = [
        text
        for text in SHARED_METHODS
        if any(text in result.methods for result in results.values())
    ]
    for rid, result in results.items():
        lines += [f"### {REGISTRY[rid].title or rid}", ""]
        methods = result.methods
        for text in shared:
            methods = methods.replace(text, "")
        if methods.strip():
            lines += [methods.strip(), ""]
        if tables := outputs[rid][0]:
            lines += [
                "Tables: " + ", ".join(f"[`{t}`]({rid}/{t})" for t in tables),
                "",
            ]
    if shared:
        lines += ["### In every comparison", ""]
        lines += [line for text in shared for line in (text.strip(), "")]
    (outcome.out_dir / "report.md").write_text("\n".join(lines))
    print(f"report: {outcome.out_dir / 'report.md'}")
