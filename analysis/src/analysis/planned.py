"""Which tests a protocol's analysis plan runs, read off the protocol itself."""

from __future__ import annotations

from protocol.assignment import answer_text, main_answer, one_level_each
from protocol.design_card import measure_name
from protocol.measures import RELATIONS, counted_answer, measures_answering, relates

_WITHIN = {"within-subjects", "paired"}
_NOT_COMPUTED = "Not computed"
_EXACT = "95%, exact binomial"
_RANK_TESTS = {
    True: ("Wilcoxon signed-rank test (two-sided)", "rank-biserial correlation"),
    False: ("Mann-Whitney U test (two-sided)", "Cliff's delta"),
}
# How large a difference is in the measure's own unit, beside a rank test.
_TYPICAL = "Typical difference (Hodges-Lehmann)"
_SAME_VALUES = "95%, from the same ordered differences"
_PASS_TESTS = {
    True: (
        "McNemar's exact test (two-sided)",
        "Difference in shares",
        "95% Wald, Bonett-Price adjusted",
    ),
    False: (
        "Fisher's exact test (two-sided)",
        "Difference in shares; odds ratio",
        "95%, Newcombe's hybrid score",
    ),
}
_SHARES = {
    True: "; with several sessions per person and condition, the exact sign test "
    "on each person's share of passed sessions",
    False: "; with several sessions per person and condition, the Mann-Whitney U "
    "test on each person's share of passed sessions",
}
# What each built-in recipe looks at when the protocol names no measure for it.
_RANK_RECIPES = {
    "typed-measures": "Survey measures",
    "fatigue-by-condition": "Fatigue ratings",
    "gaze-by-condition": "StudyGaze measures",
    "tlx-debrief": "TLX subscales",
    "stuck-episodes": "Stuck episodes: how often and how long",
    "paste-behavior": "Pastes: size and how often",
    "meyer-fragmentation": "Switches between files and segment length",
    "agent-interaction-dynamics": "Pace of agent turns",
}
# Recipes that print an order-adjusted result beside their paired test.
_ORDER_ADJUSTED = {
    "mean-comparison",
    "paired-nonparametric",
    "task-outcome-by-condition",
    *_RANK_RECIPES,
}
# With three or more conditions: one test of all of them, then every pair.
_OVERALL = {
    True: ("Friedman test", "Cochran's Q test"),
    False: ("Kruskal-Wallis test", "chi-squared test of the shares"),
}
_FATIGUE_CORRELATION = {"meyer-fragmentation", "agent-interaction-dynamics"}
_TIME = "Time to first passing test"


def _main_measure(protocol: dict) -> str:
    """The name of the measure the conclusion rests on, if there is one."""
    measures = (m for m in protocol.get("measures", []) if isinstance(m, dict))
    wanted = protocol.get("mainMeasure")
    return next((measure_name(m) for m in measures if m["id"] == wanted), "")


def _planned_test(recipe_id: str, protocol: dict) -> tuple[str, str, str, str]:
    """Outcome, test, effect size and interval, as the recipe's code computes them."""
    within = (protocol.get("participants") or {}).get("design") in _WITHIN
    if recipe_id == "mean-comparison":
        test, effect = "Paired t-test (two-sided)", "Mean difference"
        if not within:
            test = (
                "OLS ANCOVA with the pre-task covariate (two-sided)"
                if protocol.get("covariate")
                else "Pooled-variance two-sample t-test (two-sided)"
            )
        scales = {
            m.get("analysisScale", "raw")
            for m in protocol.get("measures", [])
            if isinstance(m, dict) and m["analysisRecipe"] == recipe_id
        }
        if "log" in scales:
            effect = (
                "Ratio of geometric means (log scale)"
                if scales == {"log"}
                else "Mean difference, or ratio of geometric means on the log scale"
            )
        return "Declared measures", test, effect, "95%, from the same test"
    if recipe_id in _RANK_RECIPES:
        test, effect = _RANK_TESTS[within]
        if recipe_id in _FATIGUE_CORRELATION:
            test += "; Spearman's correlation with fatigue"
        return _RANK_RECIPES[recipe_id], test, f"{_TYPICAL}; {effect}", _SAME_VALUES
    if recipe_id in {"two-group-nonparametric", "paired-nonparametric"}:
        test, effect = _RANK_TESTS[recipe_id == "paired-nonparametric"]
        return _TIME, test, f"{_TYPICAL}; {effect}", _SAME_VALUES
    test, effect, interval = _PASS_TESTS[within]
    tasks = len(protocol.get("tasks") or [])
    if tasks > (len(protocol.get("conditions") or []) if within else 1):
        test += _SHARES[within]
    if recipe_id == "two-proportion":
        return "People who passed", test, effect, interval
    if recipe_id == "task-outcome-by-condition":
        rank_test, rank_effect = _RANK_TESTS[within]
        return (
            f"People who passed; {_TIME.lower()}",
            f"{test}; {rank_test}",
            f"{effect}; {_TYPICAL[0].lower()}{_TYPICAL[1:]}; {rank_effect}",
            f"{interval}; {_SAME_VALUES}",
        )
    if recipe_id == "code-quality-by-condition":
        test, effect = _RANK_TESTS[within]
        outcome = "Code metrics, mean per session"
        return outcome, test, f"{_TYPICAL}; {effect}", _SAME_VALUES
    if recipe_id == RELATIONS:
        return (
            "Each other measure",
            "Spearman's rank correlation with the main measure, over people",
            "Rho",
            "95%, Bonett and Wright's",
        )
    described = {
        "ziegler-acceptance-rate": "Accepted inline suggestions",
        "ai-review-behavior": "Actions on inline suggestions",
        "control_arm_audit": "Recorded AI signals in sessions without AI",
    }
    if recipe_id in described:
        return described[recipe_id], "Counts only, no test", "None", "None"
    return recipe_id, "Not a built-in analysis", "Not recorded", "Not recorded"


def _related(protocol: dict, rq: str) -> list[dict]:
    """The measures whose relation with the main one answers a question."""
    main = protocol.get("mainMeasure")
    return [
        m
        for m in protocol.get("measures", [])
        if isinstance(m, dict) and m["id"] != main and m.get("rq", rq) == rq
    ]


def answering(protocol: dict, rq: str, recipe_id: str) -> list[dict]:
    """The measures whose results from this recipe answer a question."""
    if recipe_id == RELATIONS:
        return _related(protocol, rq)
    return measures_answering(protocol, rq, recipe_id)


def _by_test(protocol: dict, recipe_id: str, measures: list[dict]) -> dict:
    """The measures of one recipe, those compared by the share of an answer apart."""
    kinds: dict[bool, list[dict]] = {}
    for measure in measures:
        shares = recipe_id == "typed-measures" and counted_answer(protocol, measure)
        kinds.setdefault(bool(shares), []).append(measure)
    return kinds or {False: []}


def _with_several(row: dict, protocol: dict) -> dict:
    """The row of a study with three or more conditions, compared in pairs, or with two
    factors, compared as such."""
    conditions = len(protocol.get("conditions") or [])
    if conditions < 3 or "(two-sided)" not in row["test"]:
        return row
    if row["recipe"] == "mean-comparison":
        return {
            **row,
            "test": f"No test: it compares two conditions, and this study has "
            f"{conditions}. Choose an analysis with rank tests",
            "effect": "None",
            "interval": "None",
        }
    if protocol.get("factors"):
        shares = _PASS_TESTS[True][0]
        test = row["test"].replace(shares, "Exact sign test (two-sided)")
        effect = row["effect"]
        interval = row["interval"]
        if shares in row["test"]:  # the sign test has none
            ranks = _SAME_VALUES in interval
            interval = f"{_SAME_VALUES}, for times" if ranks else _NOT_COMPUTED
        if one_level_each(protocol):
            other, other_effect = _RANK_TESTS[False]
            test += f", and {other} where groups of people are compared"
            effect += f"; {other_effect}"
        else:
            test += " for each factor, and for whether one depends on the other"
        return {
            **row,
            "test": test,
            "effect": effect,
            "interval": interval,
            "correction": "Holm, over the two answers that aren’t the main question, "
            f"{answer_text(protocol, main)}"
            if (main := main_answer(protocol))
            else "Holm, over the three answers",
        }
    ranks, shares = _OVERALL[
        (protocol.get("participants") or {}).get("design") in _WITHIN
    ]
    overall = " and ".join(
        name
        for name, used in (
            (ranks, any(test in row["test"] for test, _ in _RANK_TESTS.values())),
            (shares, any(test in row["test"] for test, *_ in _PASS_TESTS.values())),
        )
        if used
    )
    pairs = conditions * (conditions - 1) // 2
    return {
        **row,
        "test": f"{overall[0].upper()}{overall[1:]} of all {conditions} conditions; "
        f"then each pair: {row['test']}",
        "correction": f"Holm, over the {pairs} pairs of conditions",
    }


def planned_analyses(protocol: dict) -> list[dict]:
    """What the analysis plan runs: a row per question, recipe and kind of test. The
    relations come first among those of a question, then the main measure's."""
    conditions = protocol.get("conditions") or []
    main = _main_measure(protocol)
    within = (protocol.get("participants") or {}).get("design") in _WITHIN
    rows = []
    for entry in protocol.get("analysisPlan", []):
        first = len(rows)
        for recipe_id in entry.get("recipes", []):
            outcome, test, effect, interval = _planned_test(recipe_id, protocol)
            if "(two-sided)" in test and len(conditions) == 1:
                test = (
                    "Description, no test"
                    if relates(protocol)
                    else "No test: there is one condition, so nothing is compared"
                )
                if recipe_id == "mean-comparison":
                    effect = interval = "None"
                else:
                    rate = recipe_id in {"two-proportion", "task-outcome-by-condition"}
                    effect = "Pass rate" if rate else "Median"
                    interval = (
                        _EXACT
                        if rate
                        else "95%, distribution-free, from the ordered values"
                    )
            elif recipe_id in _ORDER_ADJUSTED and len(conditions) == 2 and within:
                effect += "; also adjusted for session order"
            found = answering(protocol, entry["rq"], recipe_id)
            for shares, measures in _by_test(protocol, recipe_id, found).items():
                compared = (test, effect, interval)
                if shares:
                    compared = (
                        (test, "Share", _EXACT)
                        if len(conditions) == 1
                        else _PASS_TESTS[within]
                    )
                row = {
                    "rq": entry["rq"],
                    "recipe": recipe_id,
                    "measures": [m["id"] for m in measures],
                    "outcomes": [measure_name(m) for m in measures] or [outcome],
                    "main": main if main in map(measure_name, measures) else "",
                    **dict(zip(("test", "effect", "interval"), compared, strict=True)),
                    "correction": "Holm, over the relations"
                    if recipe_id == RELATIONS
                    else "None",
                }
                rows.append(_with_several(row, protocol))
        rows[first:] = sorted(
            rows[first:], key=lambda row: (row["recipe"] != RELATIONS, not row["main"])
        )
    return rows
