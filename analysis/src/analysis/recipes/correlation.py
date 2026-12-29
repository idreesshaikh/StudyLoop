"""How the other measures of a study go with its main one, over people."""

from dataclasses import replace
from itertools import product

import pandas as pd
from protocol.design_card import outcome_name
from protocol.measures import normalized_measures

from analysis import figures, stats
from analysis.core import Part, RecipeResult, recipe
from analysis.dataset import Dataset
from analysis.outcomes import participant_outcomes
from analysis.recipes._common import ends_of, test_rows

METHODS = (
    "Each other measure is related to the main one with Spearman's rank correlation: "
    "whether people who are higher in one tend to be higher, or lower, in the other. "
    "The 95% interval is Bonett and Wright's (2000). Up to 8 people the p-value counts "
    "every possible order. The unit is a person: their sessions are averaged first, "
    "because sessions of one person are not independent, and only people with both "
    "values count. The p-values are adjusted for the number of relations (Holm). Where "
    "a measure also goes with another one, at a rho of 0.5 or stronger, that is said "
    "beside its relation, because either can then be behind it. A "
    "relation doesn't say what causes what: something else can stand behind both. The "
    "line in a figure only shows the direction."
)


def _goes_with(name: str, others: list[tuple[str, pd.Series]]) -> str:
    """Which other measures rise and fall with this one, so that a relation can come
    from either."""
    own, found = dict(others)[name], []
    for other, values in others:
        both = pd.concat([own, values], axis=1, join="inner")
        if other == name or len(both) < 3:
            continue
        test = stats.spearman(*both.to_numpy().T.tolist(), "people")
        if abs(test.effect) >= 0.5 and test.p < stats.CLEAR:
            rho = f"{test.effect:.2f}".replace("-", "\N{MINUS SIGN}")
            found.append(f"{other} (rho {rho})")
    if not found:
        return ""
    either = "either" if len(found) == 1 else "any of them"
    return f"it goes with {' and '.join(found)} too, so {either} can be behind this"


def _by_person(dataset: Dataset, measure: dict, field: str) -> pd.Series:
    rows, protocol = dataset.analysis_rows, dataset.meta["protocol"]
    values = participant_outcomes(rows, protocol, field, measure["instrument"])
    # Someone's sessions can stand under two names when the condition was renamed.
    return (
        pd.DataFrame(
            [(person, value) for (person, _), value in values.items()],
            columns=["participantId", "value"],
        )
        .groupby("participantId")["value"]
        .mean()
    )


@recipe(
    id="correlation",
    answers=["RQ-P1"],
    title="Relations with the main measure (Spearman's \u03c1)",
)
def run(dataset: Dataset) -> RecipeResult:
    protocol = dataset.meta.get("protocol") or {}
    measures = normalized_measures(protocol)
    main = next((m for m in measures if m["id"] == protocol.get("mainMeasure")), None)
    if not main or len(measures) < 2:
        return RecipeResult(
            summary="No relation: it takes a main measure and another one."
        )

    def people(measure: dict) -> list[tuple[str, pd.Series]]:
        return [
            (outcome_name(measure, f, protocol), _by_person(dataset, measure, f))
            for f in measure["fields"]
        ]

    surveys = {s["id"]: s for s in protocol.get("instruments", {}).get("surveys", [])}
    ends = {
        outcome_name(m, f, protocol): ends_of(surveys[m["instrument"]], f)
        for m in measures
        if m["instrument"] in surveys
        for f in m["fields"]
    }
    # Results are listed with the question that a measure answers.
    ids = {outcome_name(m, f, protocol): m["id"] for m in measures for f in m["fields"]}

    explained = people(main)
    others = [row for m in measures if m is not main for row in people(m)]
    found, names, drawn, shown = [], [], {}, []
    for (name, x), (against, y) in product(others, explained):
        pairs = pd.concat({"x": x, "y": y}, axis=1, join="inner")
        both, one = f"{name} and {against}", len(explained) == 1
        test, said = None, f"It takes 3 people with both values, not {len(pairs)}."
        if len(pairs) > 2:
            values = pairs["x"].tolist(), pairs["y"].tolist()
            test = stats.spearman(
                *values, "people", "the main measure" if one else against
            )
            shown.append(f"relation-{len(drawn) + 1}")
            drawn[shown[-1]] = figures.scatter_fit(
                *(pairs, "x", "y", "people"),
                xlabel=name,
                ylabel=against,
                x_ends=ends.get(name),
                y_ends=ends.get(against),
            )
        else:
            shown.append("")
        named = {"measureId": ids[name], "measure": name if one else both}
        found.append((named, test, said))
        names.append(name)
    tested = [at for at, (_, test, _) in enumerate(found) if test and test.finding]
    adjusted = stats.holm([found[at][1].p for at in tested])
    for at, p in zip(tested, adjusted, strict=True) if len(tested) > 1 else ():
        named, test, said = found[at]
        found[at] = named, replace(test, p=p, p_unadjusted=test.p), said
    for at in tested:
        named, test, said = found[at]
        if test.p < stats.CLEAR and (note := _goes_with(names[at], others)):
            found[at] = named, stats.with_note(test, note), said
    parts = [
        Part(
            named["measureId"],
            f"{named['measure']} and {explained[0][0]}" if one else named["measure"],
            said if not test else test.line() if test.finding else test.note,
            figure,
        )
        for (named, test, said), figure in zip(found, shown, strict=True)
    ]
    return RecipeResult(
        tables={
            "people": pd.concat(
                [values.rename(name) for name, values in (*explained, *others)], axis=1
            ).reset_index(),
            "relations": test_rows(found),
        },
        figures=drawn,
        parts=tuple(parts),
        summary="\n\n".join(
            f"{named['measure']}: {part.text.rstrip('.')}."
            for (named, _, _), part in zip(found, parts, strict=True)
        ),
        methods=METHODS,
    )
