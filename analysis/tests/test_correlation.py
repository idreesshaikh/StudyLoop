"""Relations between a study's measures use each person once, with both their values."""

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import pytest
from analysis.dataset import Dataset
from analysis.planned import planned_analyses
from analysis.recipes.correlation import run
from analysis.results import result_rows
from analysis.runner import run_plan
from protocol.versioning import version_record
from scipy.stats import rankdata, spearmanr
from test_gaze_by_condition import session

from analysis import figures, stats

FIELDS = {
    "length": "durationMinutes",
    "gaze": "fixationMedianMs",
    "loss": "gazeLossPct",
}


def dataset(people, *others, main="length"):
    """A one-condition study; ``people`` are their values, one dict per session."""
    names = [main, *(others or ["gaze"])]
    protocol = {
        "protocolVersion": 7,
        "study": {"id": "example"},
        "conditions": ["Everyone"],
        "participants": {"design": "between-subjects"},
        "tasks": [{"id": "bug"}],
        "instruments": {"recorders": ["gaze"]},
        "analysisPlan": [
            {"rq": "RQ-1", "recipes": ["gaze-by-condition", "correlation"]}
        ],
        "mainMeasure": main,
        "measures": [
            {
                "id": name,
                "construct": name.capitalize(),
                "instrument": "gaze",
                "fields": [f"session.{FIELDS[name]}"],
                "analysisRecipe": "gaze-by-condition",
            }
            for name in names
        ],
    }
    rows = [
        {
            **session(person, "Everyone", **{FIELDS[k]: v for k, v in values.items()}),
            "sessionId": f"{person}-{i}",
        }
        for i, (person, values) in enumerate(people)
    ]
    return Dataset(rows, meta={"protocol": protocol})


@pytest.fixture(autouse=True)
def _close_figures():
    yield
    plt.close("all")


def _people(gaze, length):
    pairs = zip(gaze, length, strict=True)
    return [(f"P{i:02d}", {"gaze": x, "length": y}) for i, (x, y) in enumerate(pairs)]


def test_a_measure_is_related_to_the_main_one():
    data = dataset(_people(range(1, 13), [3, 1, 2, 5, 4, 7, 6, 9, 8, 11, 10, 12]))
    result = run(data)
    (row,) = result.tables["relations"].to_dict("records")
    assert row["finding"].startswith("Goes up with the main measure: rho 0.95 (95%")
    assert row["measure"] == "Gaze" and row["people"] == "12 people"
    assert "p_unadjusted" not in row  # there is one relation
    assert "doesn't say what causes what" in result.methods
    planned = planned_analyses(data.meta["protocol"])[0]
    assert planned["recipe"] == "correlation" and planned["outcomes"] == ["Gaze"]
    assert planned["test"].startswith("Spearman's rank correlation with the main")
    (shown,) = result_rows(planned, result, data.meta["protocol"])
    assert (
        shown["people"] == "12 people"
        and shown["measure"] == "Gaze"
        and shown["effect_name"] == "rho"
    )


def test_only_people_with_both_values_count_and_each_once():
    people = _people([1, 2, 3, 4, np.nan, 5], [40, 30, 20, 10, 99, None])
    people.append(("P00", {"gaze": 3, "length": 60}))  # their second session
    result = run(dataset(people))
    (row,) = result.tables["relations"].to_dict("records")
    assert row["people"] == "4 people"
    points = next(iter(result.figures.values())).axes[0].collections[0].get_offsets()
    np.testing.assert_array_equal(points, [[2, 50], [2, 30], [3, 20], [4, 10]])


def test_a_main_measure_of_two_questions_is_related_by_each():
    data = dataset(_people(range(9), [3, 1, 2, 5, 4, 7, 6, 9, 8]))
    main = data.meta["protocol"]["measures"][0]
    main["fields"].append("session.gazeLossPct")
    rows = run(data).tables["relations"]
    assert list(rows["measure"]) == ["Gaze and durationMinutes", "Gaze and gazeLossPct"]


def test_several_relations_are_adjusted_and_say_what_is_missing():
    rng = np.random.default_rng(3)
    people = [
        (f"P{i:02d}", {"length": i, "gaze": i + rng.normal(0, 4), "loss": rng.random()})
        for i in range(20)
    ]
    result = run(dataset(people, "gaze", "loss"))
    rows = result.tables["relations"]
    assert list(rows["p_value"]) == stats.holm(list(rows["p_unadjusted"]))
    assert rows["finding"][1].startswith("No clear relation with the main measure: rho")
    few = run(dataset(people[:2], "gaze", "loss"))
    assert few.figures == {} and "3 people with both values, not 2" in few.summary
    same = run(dataset(_people([5, 5, 5, 5], [1, 2, 3, 4])))
    assert "one input is constant" in same.summary


def test_a_relation_is_listed_with_the_question_it_answers():
    data = dataset(_people(range(9), [3, 1, 2, 5, 4, 7, 6, 9, 8]), "gaze", "loss")
    protocol = data.meta["protocol"]
    for measure, rq in zip(protocol["measures"], ("RQ-1", "RQ-1", "RQ-2"), strict=True):
        measure["rq"] = rq
    recipes = ["correlation", "gaze-by-condition"]
    protocol["analysisPlan"] = [
        {"rq": rq, "recipes": recipes} for rq in ("RQ-1", "RQ-2")
    ]
    planned = planned_analyses(protocol)
    said = [(row["rq"], row["recipe"], row["outcomes"]) for row in planned]
    assert said == [
        ("RQ-1", "correlation", ["Gaze"]),
        ("RQ-1", "gaze-by-condition", ["Length", "Gaze"]),
        ("RQ-2", "correlation", ["Loss"]),
        ("RQ-2", "gaze-by-condition", ["Loss"]),
    ]
    result = run(data)
    found = [result_rows(row, result, protocol) for row in (planned[0], planned[2])]
    assert [[row["measure"] for row in rows] for rows in found] == [["Gaze"], ["Loss"]]


def test_the_interval_holds_the_true_value_as_often_as_it_says():
    """For ratings, whose ties are what makes other intervals too narrow."""
    rng = np.random.default_rng(11)

    def ratings(size):
        x = rng.standard_normal(size)
        y = 0.8 * x + 0.6 * rng.standard_normal(size)
        return (np.clip(np.round(v * 1.2 + 4), 1, 7) for v in (x, y))

    true = spearmanr(*ratings(400_000)).statistic
    x, y = (rankdata(v, axis=1) - 13 for v in ratings((4000, 25)))
    rhos = (x * y).sum(1) / np.sqrt((x**2).sum(1) * (y**2).sum(1))
    held = [
        low <= true <= high
        for low, high in (stats.spearman_interval(rho, 25) for rho in rhos)
    ]
    assert 0.945 <= np.mean(held) <= 0.975


def test_few_people_get_an_exact_p_value():
    test = stats.spearman([1, 2, 3, 4, 5], [2, 4, 6, 8, 10], "people")
    assert test.p == pytest.approx(2 / 120)  # one of two orders among 5!
    assert test.ci is None and "(exact)" in test.test
    assert stats.spearman([1, 2, 3, 4], [1, 3, 2, 4], "people").p == pytest.approx(
        1 / 3
    )


def test_the_report_starts_with_the_relations(tmp_path):
    people = range(1, 13)
    agree = {"min": 1, "max": 7, "lowLabel": "No", "highLabel": "Yes"}
    data = dataset(_people(people, [3, 1, 2, 5, 4, 7, 6, 9, 8, 11, 10, 12]))
    protocol = data.meta["protocol"]
    protocol["researchQuestions"] = [{"id": "RQ-1", "text": "Do they go together?"}]
    mood = {
        "id": "mood",
        "version": "1.0",
        "title": "Mood",
        "timing": "after-study",
        "scoring": "none",
        "items": [{"id": "calm", "text": "I am calm.", "scale": agree}],
    }
    protocol["instruments"]["surveys"] = [mood]
    protocol["measures"].append(
        {
            "id": "mood_calm",
            "construct": "Calm",
            "instrument": "mood",
            "fields": ["survey_response.responses.calm"],
            "analysisRecipe": "typed-measures",
        }
    )
    protocol["analysisPlan"][0]["recipes"].append("typed-measures")
    rows = data.rows + [
        {
            **session(f"P{i - 1:02d}", "Everyone"),
            "sessionId": f"P{i - 1:02d}-{i - 1}",
            "source": "survey",
            "type": "survey_response",
            "payload": {
                "instrumentId": "mood",
                "instrumentVersion": "1.0",
                "instrumentHash": version_record(mood)["sha256"],
                "responses": {"calm": min(6, 1 + i // 2)},
            },
        }
        for i in people
    ]
    run_plan(protocol, Dataset(rows, meta=data.meta), "example", tmp_path)
    text = next(tmp_path.rglob("report.md")).read_text()
    titles = [line[4:] for line in text.splitlines() if line.startswith("### ")]
    assert titles[:5] == [
        "Gaze and Length",
        "Calm and Length",
        "Length",
        "Gaze",
        "Calm",
    ]
    assert "Goes up with the main measure: rho 0.95" in text
    assert "![Calm and Length](correlation/relation-2.png)" in text


def test_a_figure_shows_the_whole_scale():
    pairs = pd.DataFrame({"x": [2, 3, 4], "y": [10, 30, 20]})
    axes = figures.scatter_fit(pairs, "x", "y", "people", x_ends=(1, 7)).axes[0]
    low, high = axes.get_xlim()
    assert low < 1 and high > 7 and axes.get_ylim()[0] == 0
    axes = figures.scatter_fit(pairs, "x", "y", "people").axes[0]
    assert axes.get_xlim()[0] < 2 and axes.get_xlim()[1] > 4  # each dot is whole


def test_measures_that_go_together_are_named_beside_their_relations():
    """Either can be behind what looks like the relation of the other."""
    rng = np.random.default_rng(8)
    years = np.arange(30.0)
    people = [
        (f"P{i:02d}", {"length": y + rng.normal(0, 5), "gaze": -y, "loss": z})
        for i, (y, z) in enumerate(zip(years, rng.random(30), strict=True))
    ]
    notes = run(dataset(people, "gaze", "loss")).tables["relations"]["note"]
    assert not any(notes)  # the loss of gaze goes with nothing
    beside = [
        (person, {**values, "loss": values["gaze"] + rng.normal(0, 6)})
        for person, values in people
    ]
    first, second = run(dataset(beside, "gaze", "loss")).tables["relations"]["note"]
    assert first.startswith("it goes with Loss (rho 0.")
    assert first.endswith(" too, so either can be behind this") and "Gaze" in second
