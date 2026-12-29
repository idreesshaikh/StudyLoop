"""One temperature, fitted on the calibration split, applied to every question.

Kev ships a temperature fitted on its own training families and asks users to
refit it on their data; this does that from the logits a prediction file keeps.
Dividing logits by a temperature never reorders a question's options, so it
changes calibration and automation thresholds, never accuracy.
"""

from __future__ import annotations

import math

import numpy as np
from scipy import optimize


def _softmax(z: np.ndarray) -> np.ndarray:
    z = z - z.max()
    e = np.exp(z)
    return e / e.sum()


def _pairs(gold: list[dict], preds: dict[str, dict]) -> list[tuple[np.ndarray, int]]:
    """(logits, index of the consensus answer) for every labelled question."""
    out = []
    for g in gold:
        logits = preds.get(g["passageId"], {}).get("logits")
        if not logits:
            continue
        keys = list(logits["role"])
        out.append((np.array([logits["role"][k] for k in keys]), keys.index(g["role"])))
        if g["role"] != "used" or g["familiesAgreed"]:
            for qid, z in logits.items():
                if qid.startswith("f_"):
                    truth = qid[2:] in g["families"]
                    out.append((np.array([z["false"], z["true"]]), int(truth)))
    return out


def fit(gold: list[dict], preds: dict[str, dict]) -> float:
    pairs = _pairs(gold, preds)
    if not pairs:
        raise ValueError("no logits for the calibration passages")

    def nll(log_t: float) -> float:
        t = math.exp(log_t)
        return -sum(math.log(_softmax(z / t)[y] + 1e-12) for z, y in pairs) / len(pairs)

    result = optimize.minimize_scalar(nll, bounds=(-3, 3), method="bounded")
    return float(math.exp(result.x))


def apply(preds: dict[str, dict], t: float) -> list[dict]:
    rows = []
    for pid, row in preds.items():
        logits = row["logits"]
        role_keys = list(logits["role"])
        role = _softmax(np.array([logits["role"][k] for k in role_keys]) / t)
        fams = {
            qid[2:]: float(_softmax(np.array([z["false"], z["true"]]) / t)[1])
            for qid, z in logits.items()
            if qid.startswith("f_")
        }
        rows.append(
            {
                **row,
                "passageId": pid,
                "roleProbs": dict(zip(role_keys, map(float, role), strict=True)),
                "familyProbs": fams,
                "refitTemperature": t,
            }
        )
    return rows
