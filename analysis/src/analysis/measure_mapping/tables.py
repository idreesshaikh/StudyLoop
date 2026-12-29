"""LaTeX tables for the paper, generated from the evaluation reports.

Numbers are formatted, never edited by hand: rerun ``measure_mapping.py
paper-tables`` after any evaluation change.
"""

from __future__ import annotations

CAPTURE_LABEL = {
    "automatic": "automatic",
    "shipped_survey": "shipped survey",
    "declarable_survey": "declarable survey",
    "external": "external tool",
}


def _f(x: float | None, digits: int = 2) -> str:
    return "--" if x is None else f"{x:.{digits}f}"


def _ci(report: dict, key: str) -> str:
    lo, hi = report.get("ci95", {}).get(key, [None, None])
    return "" if lo is None else f" \\scriptsize[{lo:.2f}, {hi:.2f}]"


def models_table(rows: list[tuple[str, dict, dict]]) -> str:
    """rows: (display name, evaluation report, extras with latencyMs / note)."""
    lines = [
        r"\begin{table}[t]",
        r"\caption{Agreement with the three-model consensus on the test split "
        r"(papers unseen in training). Intervals: 95\,\% bootstrap over papers. "
        r"Auto@10\,\%: share of role decisions above a confidence threshold fitted "
        r"on the calibration split to keep error at or below 10\,\%.}",
        r"\label{tab:measuremap-models}",
        r"\centering\small",
        r"\begin{tabular}{lcccccr}",
        r"\toprule",
        r"Model & Role acc. & Role macro-F1 & Family micro-F1 & ECE & Auto@10\,\% "
        r"& ms/passage \\",
        r"\midrule",
    ]
    for name, r, extra in rows:
        auto = r["automation"].get("0.1", {}).get("coverage")
        lines.append(
            f"{name} & {_f(r['role']['accuracy'])} & "
            f"{_f(r['role']['macroF1'])}{_ci(r, 'roleMacroF1')} & "
            f"{_f(r['families']['microF1'])}{_ci(r, 'familyMicroF1')} & "
            f"{_f(r['role']['ece'])} & {_f(auto)} & "
            f"{extra.get('latency', '--')} \\\\"
        )
    lines += [r"\bottomrule", r"\end{tabular}", r"\end{table}"]
    return "\n".join(lines) + "\n"


def coverage_table(report: dict, *, top: int = 12) -> str:
    fams = sorted(report["families"].items(), key=lambda kv: -kv[1]["papers"])[:top]
    n = report["papersWithMeasures"]
    lines = [
        r"\begin{table}[t]",
        rf"\caption{{Measures reported as collected in {n} studies (consensus "
        r"labels; at most eleven sampled paragraphs per paper, so shares are lower "
        r"bounds) and how StudyLoop can capture them.}",
        r"\label{tab:measuremap-coverage}",
        r"\centering\small",
        r"\begin{tabular}{llr}",
        r"\toprule",
        r"Measure family & Capture in StudyLoop & Studies \\",
        r"\midrule",
    ]
    for fam, r in fams:
        name = fam.replace("_", " ")
        lines.append(
            f"{name} & {CAPTURE_LABEL[r['captureStatus']]} & "
            f"{r['papers']} ({r['paperShare']:.0%}) \\\\".replace("%", r"\,\%")
        )
    lines += [r"\midrule", r"\multicolumn{3}{l}{Studies by their hardest measure:} \\"]
    for status, r in report["papersByHardestMeasure"].items():
        share = f"{r['share']:.0%}".replace("%", r"\,\%")
        lines.append(f"\\quad {CAPTURE_LABEL[status]} & & {r['papers']} ({share}) \\\\")
    lines += [r"\bottomrule", r"\end{tabular}", r"\end{table}"]
    return "\n".join(lines) + "\n"


def agreement_table(agreement: dict, *, top: int = 8) -> str:
    fams = sorted(
        (
            (f, v)
            for f, v in agreement["families"].items()
            if v["fleissKappa"] is not None
        ),
        key=lambda kv: -kv[1]["teacherPositives"],
    )[:top]
    role = agreement["role"]
    lines = [
        r"\begin{table}[t]",
        rf"\caption{{Agreement between the three labelling models on "
        rf"{agreement['passages']} passages (Fleiss' $\kappa$). This is agreement "
        r"between models, not inter-rater reliability.}",
        r"\label{tab:measuremap-agreement}",
        r"\centering\small",
        r"\begin{tabular}{lr}",
        r"\toprule",
        r"Decision & $\kappa$ \\",
        r"\midrule",
        f"Role (used / discussed / none) & {_f(role['fleissKappa'])} \\\\",
    ]
    for fam, v in fams:
        lines.append(f"Family: {fam.replace('_', ' ')} & {_f(v['fleissKappa'])} \\\\")
    lines += [r"\bottomrule", r"\end{tabular}", r"\end{table}"]
    return "\n".join(lines) + "\n"


# The frozen promotion criterion for the fine-tuned model
# (docs/develop/measure-mapping.md): on test, family micro-F1 at least this much above
# the alias matcher's, and at least this share of role decisions automated at a
# 10 % error budget.
CRITERION_MARGIN = 0.15
CRITERION_COVERAGE = 0.5
# F1 and coverage are ratios of counts: a model exactly at the margin must not
# fail it through floating-point rounding (e.g. 73/340 - 11/170 < 0.15).
_TOLERANCE = 1e-9


def meets_criterion(report: dict, alias: dict | None) -> bool | None:
    """Whether a report meets the promotion criterion; None without the alias run."""
    if alias is None:
        return None
    margin = report["families"]["microF1"] - alias["families"]["microF1"]
    coverage = report["automation"]["0.1"]["coverage"]
    return (
        margin >= CRITERION_MARGIN - _TOLERANCE
        and coverage >= CRITERION_COVERAGE - _TOLERANCE
    )


def summary_markdown(reports: list[tuple[str, dict]], agreement: dict | None) -> str:
    """The quick evaluation summary, with inter-model agreement and the criterion."""

    def fmt(x):
        return "–" if x is None else f"{x:.3f}"

    def band(r, key):
        lo, hi = r.get("ci95", {}).get(key, [None, None])
        return "" if lo is None else f" [{lo:.2f}, {hi:.2f}]"

    lines = [
        "Scores are agreement with the three-model consensus on the test split, "
        "not correctness."
    ]
    if agreement:
        role = agreement["role"]
        lines.append(
            f"Inter-model agreement on role: Fleiss' κ {role['fleissKappa']:.2f} "
            f"over {agreement['passages']} passages; all three agree on "
            f"{role['allAgree']:.0%}."
        )
    lines += [
        "Teacher rows are scored against the other two teachers where they agree, "
        "so they cover only part of the test split.",
        f"Criterion (frozen, for the fine-tuned model): family micro-F1 at least "
        f"{CRITERION_MARGIN} above alias and auto@10% at least {CRITERION_COVERAGE}.",
        "Tuned: each family's threshold fitted on the calibration split (the "
        "criterion uses 0.5).",
        "",
        "| model | test share | role acc | role macro-F1 [95% CI] |"
        " family micro-F1 [95% CI] | family macro-F1 | tuned family micro-F1 |"
        " tuned family macro-F1 | ECE | auto@5% | auto@10% | criterion |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    alias = dict(reports).get("alias")
    for name, r in reports:
        met = meets_criterion(r, alias)
        tuned = r.get("familiesTuned", {})
        lines.append(
            f"| {name} | {r.get('coverageOfTest', 1.0):.0%} | "
            f"{fmt(r['role']['accuracy'])} | "
            f"{fmt(r['role']['macroF1'])}{band(r, 'roleMacroF1')} | "
            f"{fmt(r['families']['microF1'])}{band(r, 'familyMicroF1')} | "
            f"{fmt(r['families']['macroF1'])} | "
            f"{fmt(tuned.get('microF1'))}{band(r, 'familyMicroF1Tuned')} | "
            f"{fmt(tuned.get('macroF1'))} | {fmt(r['role']['ece'])} | "
            f"{fmt(r['automation']['0.05']['coverage'])} | "
            f"{fmt(r['automation']['0.1']['coverage'])} | "
            f"{'–' if met is None else 'meets' if met else 'no'} |"
        )
    return "\n".join(lines) + "\n"
