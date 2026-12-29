"""Scores against consensus labels; every number is agreement with that consensus.

Role metrics use all test passages. Family metrics use test passages whose
consensus role is ``used`` and whose families reached a majority, at 0.5
(``families``, the frozen criterion's) and at thresholds fitted on the
calibration split (``familiesTuned``). Automation at an error budget uses a
confidence threshold fitted on the calibration split and applied unchanged to
test. Intervals are 95 % percentile intervals from a bootstrap over papers,
since passages of one paper are not independent.
"""

from __future__ import annotations

import random
from collections import defaultdict
from itertools import pairwise

import numpy as np

from analysis.measure_mapping.families import FAMILY_IDS, ROLES

ROLE_LIST = list(ROLES)
# Family thresholds searched on the calibration split; a family gets its own only
# with enough calibration positives, otherwise the shared one (fewer overfits).
THRESHOLD_GRID = tuple(round(0.05 + 0.01 * i, 2) for i in range(91))
MIN_THRESHOLD_POSITIVES = 10


def _f1(tp: int, fp: int, fn: int) -> float:
    return 2 * tp / (2 * tp + fp + fn) if tp else 0.0


def role_scores(gold: list[dict], preds: dict[str, dict]) -> dict:
    y = [g["role"] for g in gold]
    probs = np.array(
        [
            [preds[g["passageId"]]["roleProbs"].get(r, 0.0) for r in ROLE_LIST]
            for g in gold
        ]
    )
    yhat = [ROLE_LIST[i] for i in probs.argmax(axis=1)]
    per = {}
    for r in ROLE_LIST:
        tp = sum(a == r and b == r for a, b in zip(y, yhat, strict=True))
        fp = sum(a != r and b == r for a, b in zip(y, yhat, strict=True))
        fn = sum(a == r and b != r for a, b in zip(y, yhat, strict=True))
        per[r] = {"f1": _f1(tp, fp, fn), "support": y.count(r)}
    onehot = np.array([[float(r == t) for r in ROLE_LIST] for t in y])
    conf = probs.max(axis=1)
    correct = np.array([a == b for a, b in zip(y, yhat, strict=True)])
    present = [r for r in ROLE_LIST if r in y or r in yhat]
    return {
        "n": len(y),
        "accuracy": float(correct.mean()) if len(y) else None,
        "macroF1": float(np.mean([per[r]["f1"] for r in present])) if present else None,
        "perRole": per,
        "brier": float(np.mean(np.sum((probs - onehot) ** 2, axis=1))),
        "ece": ece(conf, correct),
    }


def ece(conf: np.ndarray, correct: np.ndarray, bins: int = 10) -> float:
    total, edges = 0.0, np.linspace(0, 1, bins + 1)
    for lo, hi in pairwise(edges):
        mask = (conf > lo) & (conf <= hi) if lo > 0 else (conf >= lo) & (conf <= hi)
        if mask.any():
            total += mask.mean() * abs(conf[mask].mean() - correct[mask].mean())
    return float(total)


def _cut(threshold: float | dict[str, float], fam: str) -> float:
    return threshold.get(fam, 0.5) if isinstance(threshold, dict) else threshold


def fit_family_thresholds(
    gold: list[dict],
    preds: dict[str, dict],
    *,
    min_positives: int = MIN_THRESHOLD_POSITIVES,
) -> dict[str, float]:
    """Per-family decision thresholds fitted on (calibration) rows.

    One shared threshold maximises micro-F1; a family with at least
    ``min_positives`` positives gets the threshold that maximises its own F1.
    Ties go to the lowest threshold.
    """
    rows = [g for g in gold if g["role"] == "used" and g["familiesAgreed"]]
    if not rows:
        return dict.fromkeys(FAMILY_IDS, 0.5)
    probs = np.array(
        [
            [preds[g["passageId"]]["familyProbs"].get(f, 0.0) for f in FAMILY_IDS]
            for g in rows
        ]
    )
    truth = np.array([[f in g["families"] for f in FAMILY_IDS] for g in rows])

    def f1_at(p: np.ndarray, t: np.ndarray, cut: float) -> float:
        hit = p >= cut
        return _f1(int((hit & t).sum()), int((hit & ~t).sum()), int((~hit & t).sum()))

    shared = max(THRESHOLD_GRID, key=lambda c: f1_at(probs, truth, c))
    return {
        fam: max(THRESHOLD_GRID, key=lambda c: f1_at(probs[:, j], truth[:, j], c))
        if truth[:, j].sum() >= min_positives
        else shared
        for j, fam in enumerate(FAMILY_IDS)
    }


def family_scores(
    gold: list[dict],
    preds: dict[str, dict],
    *,
    threshold: float | dict[str, float] = 0.5,
    min_support: int = 5,
) -> dict:
    rows = [g for g in gold if g["role"] == "used" and g["familiesAgreed"]]
    per, tp_all, fp_all, fn_all = {}, 0, 0, 0
    for fam in FAMILY_IDS:
        tp = fp = fn = 0
        for g in rows:
            hit = preds[g["passageId"]]["familyProbs"].get(fam, 0.0) >= _cut(
                threshold, fam
            )
            truth = fam in g["families"]
            tp += hit and truth
            fp += hit and not truth
            fn += truth and not hit
        per[fam] = {"f1": _f1(tp, fp, fn), "support": tp + fn, "predicted": tp + fp}
        tp_all, fp_all, fn_all = tp_all + tp, fp_all + fp, fn_all + fn
    supported = [f for f in FAMILY_IDS if per[f]["support"] >= min_support]
    exact = sum(
        {
            f
            for f in FAMILY_IDS
            if preds[g["passageId"]]["familyProbs"].get(f, 0.0) >= _cut(threshold, f)
        }
        == set(g["families"])
        for g in rows
    )
    return {
        "n": len(rows),
        "microF1": _f1(tp_all, fp_all, fn_all),
        "microPrecision": tp_all / (tp_all + fp_all) if tp_all + fp_all else 0.0,
        "microRecall": tp_all / (tp_all + fn_all) if tp_all + fn_all else 0.0,
        "macroF1": float(np.mean([per[f]["f1"] for f in supported]))
        if supported
        else None,
        "macroFamilies": supported,
        "exactSetMatch": exact / len(rows) if rows else None,
        "perFamily": per,
    }


def fit_threshold(gold: list[dict], preds: dict[str, dict], budget: float) -> float:
    """Lowest confidence whose accepted calibration decisions err <= budget."""
    pairs = sorted(
        (
            (
                max(preds[g["passageId"]]["roleProbs"].values()),
                max(
                    preds[g["passageId"]]["roleProbs"],
                    key=preds[g["passageId"]]["roleProbs"].get,
                )
                == g["role"],
            )
            for g in gold
        ),
        reverse=True,
    )
    best, errors = 1.01, 0
    for i, (conf, ok) in enumerate(pairs, 1):
        errors += not ok
        tie_continues = i < len(pairs) and pairs[i][0] == conf
        if not tie_continues and errors / i <= budget:
            best = conf  # a threshold accepts every decision tied at it
    return best


def automation(gold: list[dict], preds: dict[str, dict], threshold: float) -> dict:
    accepted = [
        g for g in gold if max(preds[g["passageId"]]["roleProbs"].values()) >= threshold
    ]
    wrong = sum(
        max(
            preds[g["passageId"]]["roleProbs"],
            key=preds[g["passageId"]]["roleProbs"].get,
        )
        != g["role"]
        for g in accepted
    )
    return {
        "threshold": threshold,
        "coverage": len(accepted) / len(gold) if gold else 0.0,
        "error": wrong / len(accepted) if accepted else None,
    }


def bootstrap(
    gold: list[dict],
    preds: dict[str, dict],
    *,
    reps: int = 1000,
    seed: int = 7,
    family_thresholds: dict[str, float] | None = None,
) -> dict:
    by_paper = defaultdict(list)
    for g in gold:
        by_paper[g["arxivId"]].append(g)
    papers = sorted(by_paper)
    rng = random.Random(seed)  # noqa: S311 - resampling, not security
    stats = defaultdict(list)
    for _ in range(reps):
        sample = [
            g for pid in rng.choices(papers, k=len(papers)) for g in by_paper[pid]
        ]
        stats["roleMacroF1"].append(role_scores(sample, preds)["macroF1"])
        stats["familyMicroF1"].append(family_scores(sample, preds)["microF1"])
        if family_thresholds is not None:
            stats["familyMicroF1Tuned"].append(
                family_scores(sample, preds, threshold=family_thresholds)["microF1"]
            )
    return {
        k: [float(np.percentile(v, 2.5)), float(np.percentile(v, 97.5))]
        for k, v in stats.items()
    }


def evaluate(
    test: list[dict],
    calibration: list[dict],
    preds: dict[str, dict],
    *,
    budgets: tuple[float, ...] = (0.05, 0.10),
    reps: int = 1000,
) -> dict:
    report = {
        "role": role_scores(test, preds),
        "families": family_scores(test, preds),
        "automation": {},
        "byStratum": {},
    }
    for budget in budgets:
        threshold = fit_threshold(calibration, preds, budget) if calibration else 1.01
        report["automation"][str(budget)] = automation(test, preds, threshold)
    tuned = fit_family_thresholds(calibration, preds) if calibration else None
    if tuned is not None:
        report["familiesTuned"] = {
            "thresholds": tuned,
            **family_scores(test, preds, threshold=tuned),
        }
    for stratum in sorted({g.get("stratum") for g in test if g.get("stratum")}):
        part = [g for g in test if g.get("stratum") == stratum]
        report["byStratum"][stratum] = {
            "role": role_scores(part, preds),
            "families": family_scores(part, preds),
        }
    if reps:
        report["ci95"] = bootstrap(test, preds, reps=reps, family_thresholds=tuned)
    return report
