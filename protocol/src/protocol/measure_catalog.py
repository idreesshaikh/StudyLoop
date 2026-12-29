"""Supported measurement choices; suggestions are proposals, never calibrated claims."""

from __future__ import annotations

import copy
import hashlib
import json
import re
from importlib import resources

from protocol.measures import BEFORE, shipped_instruments

CATALOG_VERSION = "1.3"


def measure_catalog() -> list[dict]:
    return json.loads(
        resources.files("protocol")
        .joinpath("schema/measure-catalog.json")
        .read_text("utf-8")
    )


def catalog_digest() -> str:
    return hashlib.sha256(
        json.dumps(measure_catalog(), sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def catalog_entry(ident: str) -> dict | None:
    return next((row for row in measure_catalog() if row["id"] == ident), None)


def recorders_for(measure_ids, declared=()) -> list[str]:
    """The StudyGaze recorders these catalog measures are computed from, besides those
    ``declared``. One of a measure's ``orRecorders`` does instead of its own."""
    chosen, declared = set(measure_ids), set(declared)
    return list(
        dict.fromkeys(
            name
            for row in measure_catalog()
            if row["id"] in chosen and not declared & set(row.get("orRecorders", []))
            for name in row.get("recorders", [])
            if name not in declared
        )
    )


def _words(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def suggest_measures(
    text: str, design: str, *, top_k: int = 3, typed: bool = False
) -> dict:
    """Measures named in ``text``; ``typed`` also finds names it starts a word of."""
    phrase = _words(text)
    typed = typed and len(phrase) > 2
    suggestions = []
    for row in measure_catalog():
        if row["id"] in ("E1", "E14") and any(
            f" {cue} " in f" {phrase} "
            for cue in ("perceived", "perception", "felt", "self reported")
        ):
            continue
        aliases = [_words(alias) for alias in [row["construct"], *row["aliases"]]]
        matches = [
            alias
            for alias in aliases
            if alias
            and (
                f" {alias} " in f" {phrase} " or (typed and f" {phrase}" in f" {alias}")
            )
        ]
        if not matches:
            continue
        match = max(matches, key=len)
        suggestions.append(
            {
                **row,
                "matchedAlias": match,
                "designCompatible": row["recipeByDesign"].get(design) is not None,
            }
        )
    suggestions.sort(key=lambda row: (-len(row["matchedAlias"]), row["id"]))
    suggestions = suggestions[:top_k]
    return {
        "catalogVersion": CATALOG_VERSION,
        "catalogDigest": catalog_digest(),
        "method": "catalog-aliases",
        "calibrated": False,
        "abstain": not any(row["designCompatible"] for row in suggestions),
        "suggestions": suggestions,
    }


def apply_catalog_measures(protocol: dict) -> list[str]:
    """Resolve confirmed catalog ids atomically, preserving typed declarations."""
    if not any(
        isinstance(row, dict) and "catalogId" in row
        for row in protocol.get("measures", [])
    ):
        return []
    draft = copy.deepcopy(protocol)
    questions = [row.get("id") for row in draft.get("researchQuestions", [])]
    design = draft.get("participants", {}).get("design")
    catalog = measure_catalog()
    by_id = {row["id"]: row for row in catalog}
    surveys = {row["id"]: row for row in shipped_instruments()}
    outcomes = []
    problems = []
    instruments = draft.setdefault("instruments", {})
    for value in draft["measures"]:
        if isinstance(value, dict) and "catalogId" not in value:
            outcomes.append(value)
            continue
        if isinstance(value, str):
            entry = next(
                (
                    row
                    for row in catalog
                    if _words(value)
                    in [_words(row["construct"]), *map(_words, row["aliases"])]
                ),
                None,
            )
        else:
            ident = value.get("catalogId") if isinstance(value, dict) else None
            entry = by_id.get(ident) if isinstance(ident, str) else None
        if entry is None:
            problems.append(
                "An outcome has no supported capture mapping; "
                "choose a catalog measure or describe its instrument."
            )
            continue
        recipe = entry["recipeByDesign"].get(design)
        if recipe is None and entry["id"] != "S10":
            problems.append(
                f"{entry['construct']} has no supported analysis for this design."
            )
            continue
        instrument = entry["instrument"]
        recorders = entry.get("recorders", [])
        if not recorders and instruments.get(instrument, {}).get("enabled") is False:
            problems.append(
                f"{entry['construct']} requires {instrument}, which is disabled."
            )
            continue
        if recorders:
            declared = instruments.setdefault("recorders", [])
            declared.extend(recorders_for([entry["id"]], declared))
        elif instrument in surveys:
            declared = instruments.setdefault("surveys", [])
            if not any(row["id"] == instrument for row in declared):
                declared.append(copy.deepcopy(surveys[instrument]))
        elif instrument == "taskHarness":
            instruments.setdefault(instrument, {"enabled": True})
        elif instrument == "metrics":
            instruments.setdefault(
                instrument,
                {
                    "enabled": True,
                    "cadence": "end-of-session",
                    "metricSet": "code-quality-5",
                },
            )
        elif instrument == "agentCapture":
            instruments.setdefault(
                instrument,
                {
                    "enabled": True,
                    "adapter": "generic-json",
                    "contentPolicy": "metadata-only",
                },
            )
        elif instrument == "studycode" and "studycode" not in instruments:
            problems.append(
                "Editor outcomes require a declared StudyCode capture configuration."
            )
            continue
        if entry["id"] == "S10":
            draft["covariate"] = {
                "instrument": instrument,
                "field": "pre_task_covariate.score",
                "timing": "pre-task",
            }
            continue
        fields = entry["fields"]
        asked = instruments.get("surveys") or []
        if any(s["id"] == instrument and s["timing"] in BEFORE for s in asked):
            fields = [
                field.replace("survey_response.", "pre_task_covariate.", 1)
                if field.startswith("survey_response.")
                else field
                for field in fields
            ]
        measure = {
            "id": entry["id"],
            "construct": entry["construct"],
            "instrument": instrument,
            "fields": fields,
            "analysisRecipe": recipe,
            "version": CATALOG_VERSION,
        }
        rq = value.get("rq") if isinstance(value, dict) else None
        if rq in questions:
            measure["rq"] = rq
        else:
            rq = next(iter(questions), "RQ-1")
        if not any(row.get("id") == measure["id"] for row in outcomes):
            outcomes.append(measure)
        plan = draft.setdefault("analysisPlan", [])
        entry_plan = next((row for row in plan if row["rq"] == rq), None)
        if entry_plan is None:
            entry_plan = {"rq": rq, "recipes": []}
            plan.append(entry_plan)
        if recipe not in entry_plan["recipes"]:
            entry_plan["recipes"].append(recipe)
    if problems:
        return list(dict.fromkeys(problems))
    draft.get("analysisPlan", []).sort(
        key=lambda row: questions.index(row["rq"]) if row["rq"] in questions else 99
    )
    needed = 7 if instruments.get("recorders") else 6
    draft.update(
        protocolVersion=max(needed, int(draft.get("protocolVersion") or 0)),
        measureSetVersion=CATALOG_VERSION,
        measures=outcomes,
    )
    protocol.clear()
    protocol.update(draft)
    return []
