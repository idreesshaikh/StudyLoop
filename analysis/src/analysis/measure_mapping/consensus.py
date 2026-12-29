"""Majority labels from three teachers, their agreement, and paper-level splits.

A passage needs an answer from every teacher. Its role is the label at least two
teachers gave; without such a majority it is excluded and counted. A family is
positive when at least two teachers listed it. A ``used`` passage whose families
reach no majority keeps its role label but is left out of family metrics
(``familiesAgreed`` false); nothing is filled in.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from itertools import combinations

from analysis.measure_mapping.families import FAMILY_IDS, ROLES

SPLITS = (("train", 0.60), ("calibration", 0.75), ("test", 1.0))


def split_of(arxiv_id: str) -> str:
    digest = hashlib.sha256(f"measure-map-split|{arxiv_id}".encode()).digest()
    u = int.from_bytes(digest[:8], "big") / 2**64
    return next(name for name, upper in SPLITS if u < upper)


def majority(
    passages: list[dict], votes: dict[str, dict[str, dict]], teachers: list[str]
) -> tuple[list[dict], Counter]:
    """Consensus rows and a count of why passages were excluded."""
    rows, excluded = [], Counter()
    for p in passages:
        answers = [votes.get(t, {}).get(p["passageId"]) for t in teachers]
        if any(a is None for a in answers):
            excluded["missing_teacher_answer"] += 1
            continue
        role, n = Counter(a["role"] for a in answers).most_common(1)[0]
        if n < 2:
            excluded["no_role_majority"] += 1
            continue
        fam_votes = Counter(f for a in answers for f in a["families"])
        families = sorted(f for f, c in fam_votes.items() if c >= 2)
        agreed = role != "used" or bool(families)
        rows.append(
            {
                "passageId": p["passageId"],
                "arxivId": p["arxivId"],
                "split": split_of(p["arxivId"]),
                "stratum": p.get("stratum"),
                "role": role,
                "roleUnanimous": n == len(teachers),
                "families": families if role == "used" else [],
                "familiesAgreed": agreed,
                "familiesUnanimous": role == "used"
                and n == len(teachers)
                and len({tuple(sorted(a["families"])) for a in answers}) == 1,
            }
        )
    return rows, excluded


def disputed(a: dict, b: dict) -> bool:
    """Whether a third answer could change the majority of these two.

    Two answers with the same role and, for ``used``, the same families fix the
    majority: a third answer adds at most one vote to any label.
    """
    return a["role"] != b["role"] or (
        a["role"] == "used" and sorted(a["families"]) != sorted(b["families"])
    )


def majority_with_tiebreak(
    passages: list[dict],
    votes: dict[str, dict[str, dict]],
    pair: tuple[str, str],
    tiebreak: str,
) -> tuple[list[dict], Counter]:
    """:func:`majority` when the third teacher answers only the pair's disputes.

    Role, families and ``familiesAgreed`` equal those of :func:`majority` over
    all three teachers, whatever the third would have answered on undisputed
    passages. Unanimity flags count only the teachers asked (``teachersAsked``).
    """
    rows, excluded = [], Counter()
    for p in passages:
        a, b = (votes.get(t, {}).get(p["passageId"]) for t in pair)
        if a is None or b is None:
            excluded["missing_teacher_answer"] += 1
            continue
        asked = [*pair, tiebreak] if disputed(a, b) else list(pair)
        if p["passageId"] not in votes.get(asked[-1], {}):
            excluded["awaiting_tiebreak"] += 1
            continue
        got, why = majority([p], votes, asked)
        excluded.update(why)
        rows += [{**r, "teachersAsked": len(asked)} for r in got]
    return rows, excluded


def fleiss_kappa(ratings: list[list[str]], categories: list[str]) -> float | None:
    """Fleiss' kappa for items each rated by the same number of raters."""
    if not ratings:
        return None
    n = len(ratings[0])
    if n < 2 or any(len(r) != n for r in ratings):
        raise ValueError("every item needs the same number (>= 2) of ratings")
    counts = [[r.count(c) for c in categories] for r in ratings]
    total = len(ratings) * n
    p_j = [sum(row[j] for row in counts) / total for j in range(len(categories))]
    p_i = [(sum(c * c for c in row) - n) / (n * (n - 1)) for row in counts]
    p_bar, p_e = sum(p_i) / len(p_i), sum(p * p for p in p_j)
    if p_e == 1:
        return None
    return (p_bar - p_e) / (1 - p_e)


def agreement(
    passages: list[dict], votes: dict[str, dict[str, dict]], teachers: list[str]
) -> dict:
    """Inter-model agreement on role and each family, over fully answered passages."""
    complete = [
        p["passageId"]
        for p in passages
        if all(p["passageId"] in votes.get(t, {}) for t in teachers)
    ]
    roles = [[votes[t][pid]["role"] for t in teachers] for pid in complete]
    report = {
        "passages": len(complete),
        "role": {
            "fleissKappa": fleiss_kappa(roles, list(ROLES)),
            "allAgree": sum(len(set(r)) == 1 for r in roles) / max(len(roles), 1),
            "pairwiseAgreement": {
                f"{a}~{b}": sum(
                    votes[a][pid]["role"] == votes[b][pid]["role"] for pid in complete
                )
                / max(len(complete), 1)
                for a, b in combinations(teachers, 2)
            },
        },
        "families": {},
    }
    for fam in FAMILY_IDS:
        rated = [
            ["yes" if fam in votes[t][pid]["families"] else "no" for t in teachers]
            for pid in complete
        ]
        positives = sum(r.count("yes") for r in rated)
        report["families"][fam] = {
            "teacherPositives": positives,
            "fleissKappa": fleiss_kappa(rated, ["yes", "no"]) if positives else None,
        }
    return report
