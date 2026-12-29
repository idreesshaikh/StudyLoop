"""Which measures the sampled studies report, and how StudyLoop could capture them.

Descriptive, over consensus labels of all splits. A paper's measures are the
union of the families of its ``used`` passages. Passages are a sample (at most
eleven per paper), so per-paper counts are lower bounds. Reported twice: with
majority labels and with unanimous labels only. :func:`undercount` estimates
how low, from papers that also have extra labelled paragraphs.
"""

from __future__ import annotations

from collections import Counter, defaultdict

from analysis.measure_mapping.families import (
    CAPTURE_STATUSES,
    FAMILY_IDS,
    capture_status,
)

RANK = {status: i for i, status in enumerate(CAPTURE_STATUSES)}
# Qualitative methods and the catch-all family dominate the "hardest measure"
# view; it is also reported without them, so the structured measures are visible.
SET_ASIDE = ("qualitative_feedback", "other_measure")
CAPTURABLE = ("automatic", "shipped_survey", "declarable_survey")


def _hardest(families: set[str]) -> str:
    return max((capture_status(f) for f in families), key=RANK.__getitem__)


def coverage(rows: list[dict], *, unanimous_only: bool = False) -> dict:
    papers: dict[str, set[str]] = defaultdict(set)
    passages = Counter()
    for r in rows:
        if r["role"] != "used" or not r["familiesAgreed"]:
            continue
        if unanimous_only and not r["familiesUnanimous"]:
            continue
        papers[r["arxivId"]].update(r["families"])
        passages.update(r["families"])
    paper_counts = Counter(f for fams in papers.values() for f in fams)
    # A paper is as hard to replicate in StudyLoop as its least capturable measure.
    hardest = Counter(_hardest(fams) for fams in papers.values())
    structured = {a: fams - set(SET_ASIDE) for a, fams in papers.items()}
    structured = {a: fams for a, fams in structured.items() if fams}
    hardest_structured = Counter(_hardest(fams) for fams in structured.values())
    shares = [
        sum(capture_status(f) in CAPTURABLE for f in fams) / len(fams)
        for fams in papers.values()
    ]
    n, m = len(papers), len(structured)
    return {
        "papersWithMeasures": n,
        "families": {
            f: {
                "captureStatus": capture_status(f),
                "papers": paper_counts[f],
                "paperShare": paper_counts[f] / n if n else 0.0,
                "passages": passages[f],
            }
            for f in FAMILY_IDS
        },
        "papersByHardestMeasure": {
            s: {"papers": hardest[s], "share": hardest[s] / n if n else 0.0}
            for s in CAPTURE_STATUSES
        },
        "setAside": list(SET_ASIDE),
        "papersWithStructuredMeasures": m,
        "papersByHardestStructuredMeasure": {
            s: {
                "papers": hardest_structured[s],
                "share": hardest_structured[s] / m if m else 0.0,
            }
            for s in CAPTURE_STATUSES
        },
        "meanCapturableShare": sum(shares) / n if n else 0.0,
    }


def _measures(rows: list[dict]) -> dict[str, set[str]]:
    papers: dict[str, set[str]] = defaultdict(set)
    for r in rows:
        if r["role"] == "used" and r["familiesAgreed"]:
            papers[r["arxivId"]].update(r["families"])
    return papers


def undercount(rows: list[dict], extra: list[dict]) -> dict:
    """Measures per paper from its sample alone, and with extra paragraphs added.

    Only papers that have extra paragraphs are compared. The extra paragraphs are
    a sample too, so the gain is a lower bound on what the sample misses.
    """
    ids = {r["arxivId"] for r in extra}
    base = [r for r in rows if r["arxivId"] in ids]
    n = len(ids)

    def side(labelled: list[dict]) -> dict:
        papers = _measures(labelled)
        counts = Counter(f for fams in papers.values() for f in fams)
        shares = [
            sum(capture_status(f) in CAPTURABLE for f in fams) / len(fams)
            for fams in papers.values()
        ]
        return {
            "paragraphsPerPaper": len(labelled) / n if n else 0.0,
            "papersWithMeasures": len(papers),
            "familiesPerPaper": sum(map(len, papers.values())) / n if n else 0.0,
            "meanCapturableShare": sum(shares) / len(shares) if shares else 0.0,
            "families": {f: counts[f] for f in FAMILY_IDS},
        }

    return {"papers": n, "sample": side(base), "withExtra": side(base + extra)}


def undercount_markdown(report: dict) -> str:
    a, b = report["sample"], report["withExtra"]
    lines = [
        f"{report['papers']} papers with extra labelled paragraphs: measures from "
        "their sampled paragraphs alone, and with the extra paragraphs added (a "
        "lower bound on what the sample misses).",
        "",
        "| | sample | with extra |",
        "|---|---|---|",
        f"| paragraphs per paper | {a['paragraphsPerPaper']:.1f} | "
        f"{b['paragraphsPerPaper']:.1f} |",
        f"| papers with a measure | {a['papersWithMeasures']} | "
        f"{b['papersWithMeasures']} |",
        f"| measure families per paper | {a['familiesPerPaper']:.2f} | "
        f"{b['familiesPerPaper']:.2f} |",
        f"| mean capturable share | {a['meanCapturableShare']:.0%} | "
        f"{b['meanCapturableShare']:.0%} |",
        "",
        "| family | papers (sample) | papers (with extra) |",
        "|---|---|---|",
    ]
    for f in sorted(FAMILY_IDS, key=lambda f: -b["families"][f]):
        lines.append(f"| {f} | {a['families'][f]} | {b['families'][f]} |")
    return "\n".join(lines) + "\n"


def markdown(report: dict) -> str:
    lines = [
        "| family | capture | papers | share of papers | passages |",
        "|---|---|---|---|---|",
    ]
    fams = sorted(report["families"].items(), key=lambda kv: -kv[1]["papers"])
    for fam, r in fams:
        lines.append(
            f"| {fam} | {r['captureStatus']} | {r['papers']} | "
            f"{r['paperShare']:.0%} | {r['passages']} |"
        )
    lines += ["", "| hardest measure in paper | papers | share |", "|---|---|---|"]
    for status, r in report["papersByHardestMeasure"].items():
        lines.append(f"| {status} | {r['papers']} | {r['share']:.0%} |")
    lines += [
        "",
        f"Without {' and '.join(report['setAside'])} "
        f"({report['papersWithStructuredMeasures']} papers):",
        "",
        "| hardest structured measure | papers | share |",
        "|---|---|---|",
    ]
    for status, r in report["papersByHardestStructuredMeasure"].items():
        lines.append(f"| {status} | {r['papers']} | {r['share']:.0%} |")
    lines += [
        "",
        "Mean share of a paper's measure families StudyLoop can capture "
        "(automatic, shipped or declarable survey): "
        f"{report['meanCapturableShare']:.0%}",
    ]
    return "\n".join(lines) + "\n"
