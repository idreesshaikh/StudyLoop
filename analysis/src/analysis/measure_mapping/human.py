"""Human labels for MeasureMap: a blind coding kit and its scoring.

Two people label a sample of test paragraphs with the scheme and rules the
teachers were given, without seeing any teacher's or model's answer. Their
agreement with each other, and the agreement of every model and of the
consensus with the human labels, are the accuracy estimates that model labels
cannot give (#95). Scores reuse :mod:`metrics`, so they are computed exactly as
the consensus scores are.

Human gold is the adjudicated label where one exists; otherwise the label both
coders gave (provisional). A family set counts only when it is agreed: by
adjudication, or by both coders naming the same families.
"""

from __future__ import annotations

import csv
import hashlib
import io
from collections import Counter, defaultdict

from analysis.measure_mapping import metrics
from analysis.measure_mapping.families import FAMILIES, FAMILY_IDS, ROLES
from analysis.measure_mapping.teachers import RULES

COLUMNS = ("item", "paper", "section", "paragraph", "role", "families", "note")
SEED = "measuremap-human-1"


def _rank(seed: str, key: str) -> str:
    return hashlib.sha256(f"{seed}:{key}".encode()).hexdigest()


def sample(
    gold: list[dict], *, n: int = 200, per_paper: int = 4, seed: str = SEED
) -> list[dict]:
    """A proportional sample stratified by consensus role and unanimity.

    Deterministic for a seed; at most ``per_paper`` paragraphs come from one
    paper, so a few long papers cannot dominate.
    """
    strata: dict[tuple, list[dict]] = defaultdict(list)
    for g in gold:
        strata[(g["role"], bool(g.get("roleUnanimous")))].append(g)
    total = sum(len(v) for v in strata.values())
    n = min(n, total)
    quota = {k: n * len(v) / total for k, v in strata.items()}
    alloc = {k: int(q) for k, q in quota.items()}
    by_remainder = sorted(quota, key=lambda k: (alloc[k] - quota[k], str(k)))
    for k in by_remainder[: n - sum(alloc.values())]:
        alloc[k] += 1
    per: Counter = Counter()
    chosen = []
    for key in sorted(strata, key=str):
        picked = 0
        for g in sorted(strata[key], key=lambda g: _rank(seed, g["passageId"])):
            if picked == alloc[key]:
                break
            if per[g["arxivId"]] < per_paper:
                per[g["arxivId"]] += 1
                picked += 1
                chosen.append(g)
    return sorted(chosen, key=lambda g: _rank(seed, g["passageId"]))


def guidelines(items: int) -> str:
    roles = "\n".join(f"- **{k}**: {v}" for k, v in ROLES.items())
    fams = "\n".join(f"- `{f.id}`: {f.description}" for f in FAMILIES)
    return f"""# MeasureMap coding guidelines

You will label {items} paragraphs from published studies of people doing
software work with or about AI tools. Work alone: do not discuss items with the
other coder and do not look at any model's labels until both sheets are done.
These are the scheme and rules three language models were given, so human and
model labels can be compared.

For each row of your sheet, fill two columns.

**role**, exactly one of:
{roles}

**families**, only when role is `used`: every measure family below that the
paragraph says this study collected, at least one, separated by `;` (for
example `workload;completion_time`). Leave it empty for `discussed` and `none`.
{fams}

Rules:
{RULES}

If you are unsure, choose your best answer and write `unsure` in **note**.
Leave a row's role empty only if you have not coded it yet; empty rows are not
scored. Keep the `item` column unchanged.
"""


def sheet(items: list[dict], passages: dict[str, dict], coder: str) -> str:
    """One coder's CSV, in an order of its own; item codes match across coders."""
    code = {g["passageId"]: f"H{i + 1:03d}" for i, g in enumerate(items)}
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(COLUMNS)
    for g in sorted(items, key=lambda g: _rank(f"{SEED}:{coder}", g["passageId"])):
        p = passages[g["passageId"]]
        writer.writerow(
            [code[g["passageId"]], p["title"], p["section"], p["text"], "", "", ""]
        )
    return out.getvalue()


def key(items: list[dict]) -> dict[str, str]:
    return {f"H{i + 1:03d}": g["passageId"] for i, g in enumerate(items)}


def read_sheet(text: str) -> tuple[dict[str, dict], list[str]]:
    """(labels by item, problems). Uncoded rows are skipped; invalid rows reported."""
    labels, problems = {}, []
    for row in csv.DictReader(io.StringIO(text)):
        item, role = (row.get("item") or "").strip(), (row.get("role") or "").strip()
        if not role:
            continue
        fams = [f.strip() for f in (row.get("families") or "").split(";") if f.strip()]
        unknown = [f for f in fams if f not in FAMILY_IDS]
        if role not in ROLES:
            problems.append(f"{item}: role {role!r} is not one of {list(ROLES)}")
        elif unknown:
            problems.append(f"{item}: unknown families {unknown}")
        elif role == "used" and not fams:
            problems.append(f"{item}: role used needs at least one family")
        elif role != "used" and fams:
            problems.append(f"{item}: families are only for role used")
        else:
            labels[item] = {"role": role, "families": sorted(set(fams))}
    return labels, problems


def _kappa(a: list[str], b: list[str]) -> float | None:
    n = len(a)
    if not n:
        return None
    observed = sum(x == y for x, y in zip(a, b, strict=True)) / n
    ca, cb = Counter(a), Counter(b)
    expected = sum(ca[r] * cb[r] for r in ROLES) / (n * n)
    return (observed - expected) / (1 - expected) if expected < 1 else None


def human_gold(
    a: dict[str, dict],
    b: dict[str, dict],
    key_map: dict[str, str],
    consensus: dict[str, dict],
    adjudicated: dict[str, dict] | None = None,
) -> list[dict]:
    """Gold rows in the consensus format, for items both coders labelled."""
    rows = []
    for item in sorted(set(a) & set(b)):
        pid = key_map[item]
        if adjudicated and item in adjudicated:
            label, agreed = adjudicated[item], True
        elif a[item]["role"] == b[item]["role"]:
            label = a[item]
            agreed = (
                a[item]["role"] != "used" or a[item]["families"] == b[item]["families"]
            )
        else:
            continue
        rows.append(
            {
                "passageId": pid,
                "arxivId": consensus[pid]["arxivId"],
                "role": label["role"],
                "families": label["families"],
                "familiesAgreed": agreed,
            }
        )
    return rows


def consensus_predictions(consensus: dict[str, dict]) -> dict[str, dict]:
    """The consensus as a prediction file: certain about its own labels."""
    return {
        pid: {
            "roleProbs": {r: float(r == g["role"]) for r in ROLES},
            "familyProbs": {f: float(f in g["families"]) for f in FAMILY_IDS},
        }
        for pid, g in consensus.items()
    }


def score(
    a: dict[str, dict],
    b: dict[str, dict],
    key_map: dict[str, str],
    consensus: dict[str, dict],
    models: dict[str, tuple[dict[str, dict], dict[str, float] | None]],
    *,
    adjudicated: dict[str, dict] | None = None,
    reps: int = 1000,
) -> dict:
    """Coder agreement, then each model and the consensus against human gold.

    ``models`` maps a name to (predictions, family thresholds fitted on
    calibration or None).
    """
    both = sorted(set(a) & set(b))
    ra, rb = [a[i]["role"] for i in both], [b[i]["role"] for i in both]
    used = [i for i in both if a[i]["role"] == b[i]["role"] == "used"]
    tp = sum(len(set(a[i]["families"]) & set(b[i]["families"])) for i in used)
    fp = sum(len(set(b[i]["families"]) - set(a[i]["families"])) for i in used)
    fn = sum(len(set(a[i]["families"]) - set(b[i]["families"])) for i in used)
    gold = human_gold(a, b, key_map, consensus, adjudicated)
    out = {
        "itemsCodedByBoth": len(both),
        "adjudicated": len(adjudicated or {}),
        "coders": {
            "roleAgreement": sum(x == y for x, y in zip(ra, rb, strict=True))
            / len(both)
            if both
            else None,
            "roleCohensKappa": _kappa(ra, rb),
            "familyF1BetweenCoders": 2 * tp / (2 * tp + fp + fn)
            if tp + fp + fn
            else None,
            "bothUsed": len(used),
        },
        "gold": {
            "items": len(gold),
            "familyItems": sum(
                g["role"] == "used" and g["familiesAgreed"] for g in gold
            ),
            "provisional": not adjudicated,
        },
        "models": {},
    }
    entries = {"consensus": (consensus_predictions(consensus), None), **models}
    for name, (preds, thresholds) in entries.items():
        rows = [g for g in gold if g["passageId"] in preds]
        if not rows:
            continue
        entry = {
            "n": len(rows),
            "role": metrics.role_scores(rows, preds),
            "families": metrics.family_scores(rows, preds),
        }
        if thresholds:
            entry["familiesTuned"] = metrics.family_scores(
                rows, preds, threshold=thresholds
            )
        if reps:
            entry["ci95"] = metrics.bootstrap(
                rows, preds, reps=reps, family_thresholds=thresholds or None
            )
        out["models"][name] = entry
    return out


def disagreements(
    a: dict[str, dict], b: dict[str, dict], key_map: dict, passages: dict
) -> str:
    """A CSV of the items the coders disagree on, to adjudicate together."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(
        [
            *("item", "paragraph", "A role", "A families", "B role", "B families"),
            *("role", "families", "note"),  # filled in together: the adjudication
        ]
    )
    for item in sorted(set(a) & set(b)):
        if a[item] != b[item]:
            writer.writerow(
                [
                    item,
                    passages[key_map[item]]["text"],
                    a[item]["role"],
                    ";".join(a[item]["families"]),
                    b[item]["role"],
                    ";".join(b[item]["families"]),
                    "",
                    "",
                    "",
                ]
            )
    return out.getvalue()


def markdown(result: dict) -> str:
    c, g = result["coders"], result["gold"]

    def f(x):
        return "–" if x is None else f"{x:.3f}"

    lines = [
        f"Human labels: {result['itemsCodedByBoth']} items coded by both coders; "
        f"role agreement {f(c['roleAgreement'])}, Cohen's κ "
        f"{f(c['roleCohensKappa'])}; family F1 between coders "
        f"{f(c['familyF1BetweenCoders'])} on {c['bothUsed']} items both called used.",
        f"Gold: {g['items']} items ({g['familyItems']} with agreed families); "
        + (
            "provisional (no adjudication yet: items where the coders agree)."
            if g["provisional"]
            else f"{result['adjudicated']} adjudicated."
        ),
        "",
        "| labeller | n | role acc | role macro-F1 [95% CI] |"
        " family micro-F1 [95% CI] | tuned family micro-F1 [95% CI] |",
        "|---|---|---|---|---|---|",
    ]
    for name, e in result["models"].items():
        ci = e.get("ci95", {})

        def band(k, ci=ci):
            lo, hi = ci.get(k, [None, None])
            return "" if lo is None else f" [{lo:.2f}, {hi:.2f}]"

        tuned = e.get("familiesTuned", {}).get("microF1")
        lines.append(
            f"| {name} | {e['n']} | {f(e['role']['accuracy'])} | "
            f"{f(e['role']['macroF1'])}{band('roleMacroF1')} | "
            f"{f(e['families']['microF1'])}{band('familyMicroF1')} | "
            f"{f(tuned)}{band('familyMicroF1Tuned') if tuned is not None else ''} |"
        )
    return "\n".join(lines) + "\n"
