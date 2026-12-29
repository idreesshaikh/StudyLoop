"""Baselines that every learned model must beat.

* ``majority``: train-set role prior, no families.
* ``alias``: the shipped ``protocol.measure_catalog.suggest_measures`` matcher,
  mapped onto families. It has no notion of related work, so any match is "used".
* ``lexicon``: hand-written rules, frozen on 2026-12-02 before any label existed.
* ``bow``: TF-IDF unigrams and bigrams with L2-regularised logistic regression
  (multinomial for role, one binary model per family); the penalty is chosen on
  the calibration split.

Each returns prediction rows: ``{"passageId", "roleProbs", "familyProbs"}``.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from itertools import pairwise

import numpy as np
from scipy import optimize, sparse

from analysis.measure_mapping.families import FAMILY_IDS, ROLES, catalog_family_index

LEXICON = {
    "workload": r"nasa|\btlx\b|workload|task load|cognitive load|mental demand|"
    r"temporal demand|frustration",
    "usability": r"\bsus\b|system usability|usability (?:scale|questionnaire)|"
    r"umux|\bueq\b",
    "personality": r"personality|big five|\bbfi\b|extraversion|"
    r"conscientiousness|neuroticism",
    "prior_experience": r"(?:years of|prior|previous) (?:programming |professional )?"
    r"experience|experience with|proficien|expertise|skill level",
    "self_reported_comprehension": r"(?:self-?rated|perceived|reported) "
    r"(?:understanding|comprehension)",
    "self_reported_ai_use": r"(?:self-?reported|reported) (?:ai|tool) use|"
    r"manipulation check",
    "completion_time": r"completion time|time to (?:complete|solve|finish)|"
    r"time (?:taken|spent)|task time|minutes to",
    "task_success": r"correctness|accuracy|pass(?:ed)? (?:the )?(?:unit )?tests|"
    r"success rate|task success|solved",
    "fatigue": r"fatigue|tiredness",
    "stuck_episodes": r"\bstuck\b|struggl",
    "paste_behaviour": r"\bpast(?:e|ed|ing)\b|copy-?past",
    "navigation": r"file switch|switch(?:ed|ing) (?:between )?files|navigat|"
    r"context switch",
    "suggestion_acceptance": r"acceptance rate|accept(?:ed)? (?:the )?suggestions?|"
    r"suggestions? (?:were |was )?(?:accepted|rejected|shown)|"
    r"completions? (?:were )?accepted",
    "ai_interaction_logs": r"\bprompts\b|"
    r"number of (?:turns|messages|queries|interactions)|"
    r"(?:chat|conversation|interaction) logs?",
    "code_quality": r"code quality|complexity|static analysis|\blint|vulnerab|"
    r"maintainab|"
    r"code smell|sonar",
    "trust_reliance": r"\btrust|relian",
    "perceived_usefulness": r"usefulness|satisf|preference|acceptance model|\btam\b|"
    r"attitude",
    "self_assessment": r"confiden|self-?efficacy|perceived productivity",
    "knowledge_test": r"\bquiz|knowledge test|post-?test|learning gain",
    "qualitative_feedback": r"interview|think[- ]aloud|open-?ended|thematic|"
    r"qualitative|screen record",
    "physiological": r"eye[- ]?track|\beeg\b|heart rate|fnirs|physiolog|\bgaze\b",
}
_LEXICON = {k: re.compile(v, re.IGNORECASE) for k, v in LEXICON.items()}
_RELATED = re.compile(
    r"et al\.|prior (?:work|studies|research)|previous (?:work|studies|research)|"
    r"\[\d+(?:[,–-]\s*\d+)*\]|have (?:shown|found|reported)|future work|"
    r"we recommend|researchers should|literature",
    re.IGNORECASE,
)
_STUDY = re.compile(
    r"\bwe (?:measured|collected|recorded|asked|administered|computed|logged|"
    r"captured|tracked|assessed|used)|participants (?:completed|filled|rated|answered|"
    r"were asked|reported)|our (?:study|participants|experiment)|in (?:this|our) study",
    re.IGNORECASE,
)
_METHOD = re.compile(
    r"method|study|experiment|design|procedure|measure|participant|"
    r"data collection|setup|protocol|result",
    re.IGNORECASE,
)


def _row(pid: str, role: dict[str, float], fams: dict[str, float]) -> dict:
    return {
        "passageId": pid,
        "roleProbs": role,
        "familyProbs": {f: float(fams.get(f, 0.0)) for f in FAMILY_IDS},
    }


def _hard(role: str) -> dict[str, float]:
    return {r: float(r == role) for r in ROLES}


def majority(train: list[dict], passages: list[dict]) -> list[dict]:
    counts = Counter(r["role"] for r in train)
    total = sum(counts.values())
    prior = {r: counts[r] / total for r in ROLES}
    return [_row(p["passageId"], prior, {}) for p in passages]


def alias(passages: list[dict]) -> list[dict]:
    from protocol.measure_catalog import suggest_measures

    index = catalog_family_index()
    rows = []
    for p in passages:
        found = suggest_measures(p["text"], "between-subjects", top_k=100)
        fams = {index[s["id"]] for s in found["suggestions"] if s["id"] in index}
        rows.append(
            _row(
                p["passageId"],
                _hard("used" if fams else "none"),
                dict.fromkeys(fams, 1.0),
            )
        )
    return rows


def lexicon(passages: list[dict]) -> list[dict]:
    rows = []
    for p in passages:
        fams = {f for f, rx in _LEXICON.items() if rx.search(p["text"])}
        if not fams:
            role = "none"
        elif _STUDY.search(p["text"]):
            role = "used"
        elif _RELATED.search(p["text"]) or not _METHOD.search(p["section"]):
            role = "discussed"
        else:
            role = "used"
        rows.append(
            _row(
                p["passageId"],
                _hard(role),
                dict.fromkeys(fams, 1.0) if role == "used" else {},
            )
        )
    return rows


# --- bag of words -----------------------------------------------------------

_TOKEN = re.compile(r"[a-z][a-z0-9\-]+")


def _features(text: str) -> list[str]:
    words = _TOKEN.findall(text.lower())
    return words + [f"{a} {b}" for a, b in pairwise(words)]


class Vectorizer:
    def __init__(self, texts: list[str], min_df: int = 2, max_features: int = 30000):
        df = Counter(f for t in texts for f in set(_features(t)))
        kept = [f for f, c in df.most_common(max_features) if c >= min_df]
        self.vocab = {f: i for i, f in enumerate(kept)}
        n = len(texts)
        self.idf = np.array([math.log((1 + n) / (1 + df[f])) + 1 for f in kept])

    def __call__(self, texts: list[str]) -> sparse.csr_matrix:
        rows, cols, vals = [], [], []
        for i, text in enumerate(texts):
            tf = Counter(f for f in _features(text) if f in self.vocab)
            for f, c in tf.items():
                rows.append(i)
                cols.append(self.vocab[f])
                vals.append((1 + math.log(c)) * self.idf[self.vocab[f]])
        x = sparse.csr_matrix((vals, (rows, cols)), shape=(len(texts), len(self.vocab)))
        norms = np.sqrt(np.asarray(x.multiply(x).sum(axis=1))).ravel()
        norms[norms == 0] = 1
        return sparse.diags(1 / norms) @ x


def _fit_softmax(x: sparse.csr_matrix, y: np.ndarray, k: int, lam: float) -> np.ndarray:
    n, d = x.shape
    onehot = np.eye(k)[y]

    def loss(w_flat: np.ndarray) -> tuple[float, np.ndarray]:
        w = w_flat.reshape(d + 1, k)
        z = x @ w[:-1] + w[-1]
        z -= z.max(axis=1, keepdims=True)
        p = np.exp(z)
        p /= p.sum(axis=1, keepdims=True)
        value = -np.sum(onehot * np.log(p + 1e-12)) / n + lam * np.sum(w[:-1] ** 2) / 2
        g = (p - onehot) / n
        grad = np.vstack([x.T @ g + lam * w[:-1], g.sum(axis=0)])
        return value, grad.ravel()

    result = optimize.minimize(
        loss,
        np.zeros((d + 1) * k),
        jac=True,
        method="L-BFGS-B",
        options={"maxiter": 500},
    )
    return result.x.reshape(d + 1, k)


def _softmax_predict(x: sparse.csr_matrix, w: np.ndarray) -> np.ndarray:
    z = x @ w[:-1] + w[-1]
    z -= z.max(axis=1, keepdims=True)
    p = np.exp(z)
    return p / p.sum(axis=1, keepdims=True)


def bow(
    train: list[dict],
    calibration: list[dict],
    passages: list[dict],
    lambdas: tuple[float, ...] = (1e-4, 1e-3, 1e-2),
) -> tuple[list[dict], dict]:
    """``train``/``calibration`` rows carry ``text``, ``role`` and ``families``."""
    vec = Vectorizer([r["text"] for r in train])
    x_tr, x_ca = vec([r["text"] for r in train]), vec([r["text"] for r in calibration])
    x_te = vec([p["text"] for p in passages])
    roles = list(ROLES)
    y_tr = np.array([roles.index(r["role"]) for r in train])
    y_ca = np.array([roles.index(r["role"]) for r in calibration])

    def nll(p: np.ndarray, y: np.ndarray) -> float:
        return float(-np.mean(np.log(p[np.arange(len(y)), y] + 1e-12)))

    fits = {lam: _fit_softmax(x_tr, y_tr, len(roles), lam) for lam in lambdas}
    lam_role = min(
        lambdas, key=lambda lam: nll(_softmax_predict(x_ca, fits[lam]), y_ca)
    )
    p_role = _softmax_predict(x_te, fits[lam_role])

    fam_tr = [r for r in train if r["role"] == "used" and r.get("familiesAgreed", True)]
    fam_ca = [
        r for r in calibration if r["role"] == "used" and r.get("familiesAgreed", True)
    ]
    xf_tr, xf_ca = vec([r["text"] for r in fam_tr]), vec([r["text"] for r in fam_ca])
    p_fam, chosen = {}, {}
    for fam in FAMILY_IDS:
        y = np.array([int(fam in r["families"]) for r in fam_tr])
        if y.sum() == 0 or y.sum() == len(y):
            p_fam[fam] = np.full(len(passages), float(y.mean()) if len(y) else 0.0)
            continue
        yc = np.array([int(fam in r["families"]) for r in fam_ca])
        fam_fits = {lam: _fit_softmax(xf_tr, y, 2, lam) for lam in lambdas}
        best = min(
            lambdas, key=lambda lam: nll(_softmax_predict(xf_ca, fam_fits[lam]), yc)
        )
        chosen[fam] = best
        p_fam[fam] = _softmax_predict(x_te, fam_fits[best])[:, 1]
    rows = [
        _row(
            p["passageId"],
            {r: float(p_role[i, j]) for j, r in enumerate(roles)},
            {f: float(p_fam[f][i]) for f in FAMILY_IDS},
        )
        for i, p in enumerate(passages)
    ]
    return rows, {
        "roleLambda": lam_role,
        "familyLambdas": chosen,
        "vocabulary": len(vec.vocab),
    }
