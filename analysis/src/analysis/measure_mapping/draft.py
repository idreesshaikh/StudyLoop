"""Draft an unreviewed evidence map of a paper's measures with a decision model.

The model is reached over the System One HTTP API (``POST /v1/systemone``) that
``kev.serve`` implements, so StudyLoop itself never loads model weights. Every
relation it drafts is ``unreviewed`` and carries the model's probability as
``extractionConfidence``; applicability stays ``unknown``. A paragraph whose role
confidence is below the calibrated threshold, or whose request fails, yields no
relation: the draft abstains rather than guesses, and reports what it skipped.
A researcher imports the draft through the existing evidence workflow
(``docs/develop/evidence-workflow.md``), where review and approval stay with people.

Before drafting, the served model is checked against the one that was evaluated
(the ``<predictions>.meta.json`` the scorer writes): the same run, unchanged
weights, temperature, backend and precision, and no truncated or shortened
input. A mismatch or an unreachable server drafts nothing, so the calibrated
threshold is only ever applied to the model it was fitted for. The model card
carries no weights digest, so the check reads the evaluated directory, not the
server's memory: restart the server after retraining, and pin a Hub model to a
revision (``owner/name@revision``) so that it cannot move under the check.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import math
import re
import urllib.request
from collections.abc import Callable
from pathlib import Path

from protocol.measure_catalog import measure_catalog

from analysis.measure_mapping import kev_export
from analysis.measure_mapping.families import (
    AUTOMATIC_INSTRUMENTS,
    capture_status,
    family,
)

AVAILABILITY = {
    "automatic": "available",
    "shipped_survey": "available",
    "declarable_survey": "unknown",
    "external": "external",
}

Score = Callable[[dict], dict | None]

# Anything a request can fail with: refused, reset or dropped connections and
# timeouts (OSError), replies that are not HTTP, and bodies of the wrong shape.
_REQUEST_ERRORS = (
    OSError,
    http.client.HTTPException,
    LookupError,
    TypeError,
    ValueError,
)
# Kev's own rule for a Hub repo id (kev.checkpoint.HUB_ID), checked only when
# the scorer did not record which kind of run it scored.
_HUB_ID = re.compile(r"[\w.-]+/[\w.-]+(@[\w.-]+)?")


def systemone(
    base_url: str, *, model: str = "kev-latest", timeout: float = 60
) -> Score:
    """A scorer for a System One endpoint; returns None when the request fails."""

    def score(request: dict) -> dict | None:
        body = {
            "state": request["state"],
            "model": model,
            "questions": request["questions"],
        }
        req = urllib.request.Request(  # noqa: S310 - researcher-configured endpoint
            base_url.rstrip("/") + "/v1/systemone",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:  # noqa: S310
                answers = json.loads(response.read())["answers"]
        except _REQUEST_ERRORS:
            return None
        return answers if isinstance(answers, dict) else None

    return score


def served_model(base_url: str, *, timeout: float = 10) -> dict | None:
    """The model card of a kev.serve endpoint (``GET /v1/models``), or None."""
    try:
        with urllib.request.urlopen(  # noqa: S310 - researcher-configured endpoint
            base_url.rstrip("/") + "/v1/models", timeout=timeout
        ) as response:
            card = json.loads(response.read())["models"][0]
    except _REQUEST_ERRORS:
        return None
    return card if isinstance(card, dict) else None


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def weights_sha256(run_dir: Path) -> str | None:
    """Kev's weights digest for a local run: the adapter file's sha256, or over
    every backbone shard's for full weights (``Checkpoint.weights_sha256``)."""
    adapter = run_dir / "adapter_model.safetensors"
    if adapter.exists():
        return _sha256(adapter)
    shards = sorted(run_dir.glob("model*.safetensors"))
    if not shards:
        return None
    lines = "".join(f"{p.name}:{_sha256(p)}\n" for p in shards)
    return hashlib.sha256(lines.encode()).hexdigest()


def is_hub_run(evaluated: dict) -> bool:
    """Whether the evaluated run was a Hub repo id rather than a local directory."""
    if "hub" in evaluated:
        return bool(evaluated["hub"])
    run = evaluated["run"]
    return _HUB_ID.fullmatch(run) is not None and not Path(run).expanduser().is_dir()


def check_served(card: dict | None, evaluated: dict) -> list[str]:
    """Why the served model is not the evaluated one; empty when it is."""
    if card is None:
        return ["no model server answered"]
    missing = [
        k
        for k in ("run", "temperature", "maxState", "backend", "dtype")
        if evaluated.get(k) is None
    ]
    if missing:
        return [
            f"the evaluation did not record its {', '.join(missing)}; "
            "score the model again with measure_mapping_kev.py score"
        ]
    problems = []
    run = card.get("run") or ""
    resolved = evaluated.get("runResolved")
    hub = is_hub_run(evaluated)
    if hub:
        if run != evaluated["run"]:
            problems.append(
                f"it serves {run!r}, but {evaluated['run']!r} was evaluated"
            )
    elif not Path(run).expanduser().is_absolute():
        # A relative path is relative to wherever the server started.
        problems.append(
            f"it names its run by the relative path {run!r}; "
            "start kev.serve with an absolute --run"
        )
    elif not resolved or Path(run).expanduser().resolve() != Path(resolved):
        problems.append(f"it serves {run!r}, but {evaluated['run']!r} was evaluated")
    temperature = card.get("temperature")
    if not isinstance(temperature, int | float) or not math.isclose(
        temperature, evaluated["temperature"], rel_tol=1e-6
    ):
        problems.append(
            f"it scores at temperature {temperature}, "
            f"the evaluation at {evaluated['temperature']}"
        )
    for key in ("backend", "dtype"):
        if card.get(key) != evaluated[key]:
            problems.append(
                f"it runs with {key} {card.get(key)!r}, "
                f"the evaluation with {evaluated[key]!r}"
            )
    if card.get("truncate_states"):
        problems.append("it truncates long paragraphs, which the evaluation never did")
    if (card.get("max_state_tokens") or 0) < evaluated["maxState"]:
        problems.append(
            f"it admits {card.get('max_state_tokens')} state tokens, "
            f"fewer than the evaluated {evaluated['maxState']}"
        )
    if not hub:
        found = weights_sha256(Path(resolved)) if resolved else None
        if found is None:
            problems.append("the evaluated run directory no longer holds its weights")
        elif found != evaluated.get("weightsSha256"):
            problems.append("its weights changed after the evaluation")
    return problems


def model_label(evaluated: dict) -> str:
    """The run's name for documents people share: a Hub id as is, a local run by
    its directory name, never its path on this machine."""
    if is_hub_run(evaluated):
        return evaluated["run"]
    for path in (evaluated.get("runResolved"), evaluated["run"]):
        name = Path(path).expanduser().name if path else ""
        if name not in ("", ".", ".."):
            return name
    return "a local Kev run"


def provenance(
    evaluated: dict,
    *,
    report: str,
    threshold: float,
    budget: float | None,
    families_fitted: bool = False,
) -> str:
    """Sentences a reader of the draft can trace back to the evaluation."""
    weights = (evaluated.get("weightsSha256") or "unknown")[:12]
    kev = evaluated.get("kevRevision") or "unknown"
    fitted = (
        f"fitted on the MeasureMap calibration split for a {budget:.0%} error "
        f"budget (evaluation report {report})"
        if budget is not None
        else "set by hand"
    )
    return (
        f"Model: {model_label(evaluated)} (weights sha256 {weights}, Kev {kev}, "
        f"temperature {evaluated['temperature']:.3f}). Paragraphs with role "
        f"confidence below {threshold:.3f} were skipped; the threshold was {fitted}."
        + (
            " Each family's decision threshold was fitted on the same split."
            if families_fitted
            else ""
        )
    )


def _prediction(passage_id: str, answers: dict | None) -> dict | None:
    """The answers as a prediction row; None when they are missing or malformed."""
    try:
        row = kev_export.prediction(passage_id, answers)
    except (AttributeError, LookupError, TypeError, ValueError):
        return None
    probs = [*row["roleProbs"].values(), *row["familyProbs"].values()]
    return row if all(0.0 <= p <= 1.0 for p in probs) else None


def _measure(fam_id: str) -> dict:
    fam = family(fam_id)
    rows = [r for r in measure_catalog() if r["id"] in set(fam.catalog_ids)]
    # What StudyLoop records itself comes before what needs StudyGaze.
    rows = [r for r in rows if r["instrument"] in AUTOMATIC_INSTRUMENTS] or rows
    instruments = sorted({r["instrument"] for r in rows})
    fields = sorted({f for r in rows for f in r["fields"]})
    single = instruments[0] if len(instruments) == 1 else None
    return {
        "id": fam_id,
        "construct": fam_id.replace("_", " "),
        "definition": fam.description,
        "instrument": single,
        "datasetFields": fields if single else None,
        "analysisRecipe": None,
    }


def draft(
    paper: dict,
    paragraphs: list[dict],
    score: Score,
    *,
    role_threshold: float,
    family_threshold: float | dict[str, float] = 0.5,
    model_name: str = "kev",
    provenance_note: str | None = None,
) -> tuple[dict, dict]:
    """(evidence map, summary). ``paper`` has arxivId, title and version."""
    pub_id = f"arxiv-{paper['arxivId']}"
    study_id = f"{pub_id}-study"
    relations, found, summary = (
        [],
        {},
        {"paragraphs": len(paragraphs), "failed": 0, "abstained": 0, "used": 0},
    )
    for p in paragraphs:
        passage = {
            "passageId": f"{paper['arxivId']}#{p['index']}",
            "title": paper["title"],
            "section": p["section"],
            "text": p["text"],
        }
        row = _prediction(passage["passageId"], score(kev_export.request(passage)))
        if row is None:
            summary["failed"] += 1
            continue
        role = max(row["roleProbs"], key=row["roleProbs"].get)
        confidence = row["roleProbs"][role]
        if confidence < role_threshold:
            summary["abstained"] += 1
            continue
        if role != "used":
            continue
        summary["used"] += 1
        for fam_id, prob in sorted(row["familyProbs"].items()):
            cut = (
                family_threshold.get(fam_id, 0.5)
                if isinstance(family_threshold, dict)
                else family_threshold
            )
            if prob < cut:
                continue
            found[fam_id] = max(found.get(fam_id, 0.0), prob)
            relations.append(
                {
                    "id": f"{pub_id}-p{p['index']}-{fam_id}",
                    "studyId": study_id,
                    "target": fam_id,
                    "kind": "reported-method-use",
                    "claimType": "reported-fact",
                    "claim": "The study reports collecting: "
                    + family(fam_id).description,
                    "passage": {
                        "publicationId": pub_id,
                        "location": f"{p['section']}, paragraph {p['index']}",
                        "text": p["text"],
                    },
                    "review": {
                        "status": "unreviewed",
                        "reviewers": [],
                        "notes": f"Drafted by {model_name} (MeasureMap); "
                        "not reviewed by a person.",
                    },
                    "extractionConfidence": round(min(confidence, prob), 4),
                    "evidenceQuality": "unknown",
                    "applicability": {
                        "status": "unknown",
                        "context": "Not assessed; drafted from the paper text.",
                        "reasons": [],
                        "constraints": [],
                        "missingFacts": [],
                    },
                }
            )
    measures = [_measure(f) for f in sorted(found)]
    document = {
        "schemaVersion": 1,
        "mapId": f"measuremap-{paper['arxivId']}",
        "mapVersion": "0.1.0",
        "description": (
            f"Unreviewed draft of the measures reported in "
            f"'{paper['title']}', proposed by {model_name}. Every relation "
            "needs a person's review before it can support a decision."
            + (f" {provenance_note}" if provenance_note else "")
        ),
        "publications": [
            {
                "id": pub_id,
                "source": f"arxiv:{paper['arxivId']}",
                "title": paper["title"],
                "version": paper.get("version"),
            }
        ],
        "studies": [
            {
                "id": study_id,
                "publicationIds": [pub_id],
                "researchQuestions": [],
                "designFamily": None,
                "population": None,
                "tasks": None,
                "conditions": None,
                "constructs": [m["construct"] for m in measures],
                "measures": measures,
                "analysisAssumptions": None,
                "limitations": None,
                "captureRequirements": [
                    {
                        "measureId": m["id"],
                        "producer": m["instrument"]
                        if capture_status(m["id"]) == "automatic"
                        else None,
                        "eventTypes": None,
                        "availability": AVAILABILITY[capture_status(m["id"])],
                    }
                    for m in measures
                ],
            }
        ],
        "relations": relations,
    }
    summary["measures"] = {m["id"]: capture_status(m["id"]) for m in measures}
    return document, summary
