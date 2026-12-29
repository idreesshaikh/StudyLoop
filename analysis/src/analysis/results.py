"""Every test of an analysis in one table, whichever recipe ran it."""

from __future__ import annotations

import math
from math import nan

from protocol.design_card import outcome_name
from protocol.measures import RELATIONS

from analysis.core import RecipeResult

COLUMNS = [
    "rq",
    "recipe",
    "measure",
    "test",
    "finding",
    "p_value",
    "p_unadjusted",
    "difference",
    "ci_low",
    "ci_high",
    "unit",
    "effect_name",
    "effect",
    "people",
    "order_adjusted_effect",
    "order_adjusted_p_value",
    "note",
]
# What a recipe's own name for a measure, or for a table with one test, stands for.
_NAMES = {
    "episodesPerHour": "Stuck episodes per hour",
    "durationMinutes": "Minutes per stuck episode",
    "charCount": "Paste size",
    "pastesPerHour": "Pastes per hour",
    "rate_test": "File switches per hour",
    "segment_test": "Segment length",
    "rate_vs_fatigue_test": "File switches per hour and fatigue",
    "cadence_test": "Pace of agent turns",
    "turns_vs_fatigue_test": "Agent turns per hour and fatigue",
    "pass_rate_test": "People who passed",
    "first_green_test": "Time to first passing test",
}


def result_rows(
    planned: dict, result: RecipeResult | None, protocol: dict, reason: str = ""
) -> list[dict]:
    """
    One row per test a recipe ran for one entry of ``planned_analyses``. Without a test
    the row says why, or what the recipe found instead.
    """
    declared = {
        m["id"]: m
        for m in protocol.get("measures", [])
        if isinstance(m, dict) and m["analysisRecipe"] == planned["recipe"]
    }
    everything = {m["id"] for m in protocol.get("measures", []) if isinstance(m, dict)}
    known = everything if planned["recipe"] == RELATIONS else declared.keys()
    elsewhere = known - set(planned["measures"])

    def name(row: dict, table: str) -> str:
        if measure := declared.get(row.get("measureId")):
            return outcome_name(measure, row["field"], protocol)
        own = row.get("measure") or row.get("subscale") or row.get("metric") or table
        return _NAMES.get(own, ", ".join(planned["outcomes"]) if own == "test" else own)

    def tidy(row: dict) -> dict:
        """A comparison of logarithms, given as the ratio it stands for."""
        if row.get("scale") != "log":
            return row
        return {
            **row,
            "difference": row["ratio"],
            "unit": "ratio",
            "ci_low": row["ratio_ci_low"],
            "ci_high": row["ratio_ci_high"],
            "order_adjusted_effect": math.exp(row.get("order_adjusted_effect", nan)),
        }

    rows = [
        {**tidy(row), "measure": name(row, table)}
        for table, frame in (result.tables if result else {}).items()
        if "finding" in frame
        for row in frame.to_dict("records")
        if row.get("measureId") not in elsewhere
    ]
    if not rows:
        found = reason or (result.summary if result else "")
        rows = [
            {
                "measure": ", ".join(planned["outcomes"]),
                "note": " ".join(found.split()),
            }
        ]
    keys = {"rq": planned["rq"], "recipe": planned["recipe"]}
    return [{c: {**row, **keys}.get(c) for c in COLUMNS} for row in rows]
