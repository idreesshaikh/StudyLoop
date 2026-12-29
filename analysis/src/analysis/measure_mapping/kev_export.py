"""Passages as typed-decision requests for Kev (TypeSafe System One format).

One request per passage: a ``role`` choice and one yes/no (``noul``) question per
family, asking whether the paragraph says this study collected that measure. The
same questions are used for zero-shot runs and fine-tuning. Family questions are
left out of training rows whose family labels reached no majority, unless the
row carries the teachers' vote shares as soft targets (``shares``), which Kev's
trainer fits with cross-entropy against the distribution.
"""

from __future__ import annotations

from analysis.measure_mapping.families import FAMILIES, ROLES

ROLE_INSTRUCTIONS = (
    "Does this paragraph from a study of people doing software work with AI tools "
    "describe a measure that this study itself collected?"
)


def family_question(description: str) -> str:
    return (
        "Does the paragraph say that this study itself collected this measure: "
        f"{description}"
    )


def vote_shares(votes: list[dict]) -> dict:
    """Role shares over every teacher; family shares among teachers saying used."""
    users = [v for v in votes if v["role"] == "used"]
    return {
        "role": {r: sum(v["role"] == r for v in votes) / len(votes) for r in ROLES},
        "families": {
            f.id: sum(f.id in v["families"] for v in users) / len(users)
            if users
            else 0.0
            for f in FAMILIES
        },
    }


def request(
    passage: dict, gold: dict | None = None, shares: dict | None = None
) -> dict:
    questions: dict[str, dict] = {
        "role": {
            "type": "choice",
            "instructions": ROLE_INSTRUCTIONS,
            "criteria": dict(ROLES),
        },
    }
    soft_families = shares is not None and gold is not None and gold["role"] == "used"
    with_families = (
        gold is None
        or gold["role"] != "used"
        or gold["familiesAgreed"]
        or soft_families
    )
    if with_families:
        for fam in FAMILIES:
            questions[f"f_{fam.id}"] = {
                "type": "noul",
                "instructions": family_question(fam.description),
            }
    if gold is not None:
        questions["role"]["label"] = gold["role"]
        if shares is not None:
            questions["role"]["target"] = shares["role"]
        if with_families:
            for fam in FAMILIES:
                question = questions[f"f_{fam.id}"]
                question["label"] = fam.id in gold["families"]
                if soft_families:  # non-used rows keep "no family", as hard rows do
                    share = shares["families"][fam.id]
                    question["target"] = {"false": 1 - share, "true": share}
    return {
        "_meta": {"passageId": passage["passageId"]},
        "state": {
            "paper": passage["title"],
            "section": passage["section"],
            "paragraph": passage["text"],
        },
        "questions": questions,
    }


def prediction(passage_id: str, answers: dict) -> dict:
    """A Kev ``/v1/systemone`` answer object as a prediction row."""
    role = answers["role"]
    return {
        "passageId": passage_id,
        "roleProbs": {r: float(role["probabilities"].get(r, 0.0)) for r in ROLES},
        "familyProbs": {
            fam.id: float(answers[f"f_{fam.id}"]["noul"]) for fam in FAMILIES
        },
    }
