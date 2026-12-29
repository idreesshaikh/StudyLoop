"""Questions with two answers: planned and compared by the share of one of them."""

import pytest
from analysis.dataset import Dataset
from analysis.planned import planned_analyses
from analysis.planner import PlanInput, plan_study
from analysis.power import fisher_power, mcnemar_power
from analysis.recipes import typed_measures
from analysis.stats import paired_pass_rates
from protocol.measures import counted_answer, own_statements
from protocol.versioning import version_record
from scipy import stats as sps

ASKED, MEASURE = own_statements(["Would you send it?"], points=2, low="No", high="Yes")


def study(design="within-subjects", tasks=2, **survey):
    asked = {**ASKED, **survey}
    return {
        "protocolVersion": 7,
        "conditions": ["A", "B"],
        "participants": {
            "design": design,
            "planned": 24,
            "counterbalanced": True,
            "tasksPerCondition": tasks if design != "within-subjects" else tasks // 2,
        },
        "tasks": [
            {"id": f"t{i}", "title": f"T{i}", "description": "Do it."}
            for i in range(tasks)
        ],
        "instruments": {"surveys": [asked]},
        "measures": [MEASURE],
        "analysisPlan": [{"rq": "RQ-1", "recipes": ["typed-measures"]}],
    }


def answered(protocol, answers):
    """One session for each (person, condition, answer)."""
    asked = protocol["instruments"]["surveys"][0]
    item = asked["items"][0]["id"]
    rows = [
        {
            "type": "survey_response",
            "sessionId": f"{person}-{condition}",
            "participantId": person,
            "condition": condition,
            "seq": i,
            "ts": f"2026-12-27T10:{i:02d}:00.000Z",
            "payload": {
                "instrumentId": asked["id"],
                "instrumentVersion": asked["version"],
                "instrumentHash": version_record(asked)["sha256"],
                "responses": {item: answer},
            },
        }
        for i, (person, condition, answer) in enumerate(answers)
    ]
    return typed_measures.run(Dataset(rows, meta={"protocol": protocol}))


def test_only_an_answer_given_once_per_condition_is_a_share():
    assert counted_answer(study(), MEASURE) == "Yes"
    assert counted_answer(study("between-subjects", tasks=1), MEASURE) == "Yes"
    assert counted_answer(study(tasks=4), MEASURE) is None
    assert counted_answer(study(timing="each-picture"), MEASURE) is None
    ratings, measure = own_statements(["Would you send it?"])
    rated = {**study(), "instruments": {"surveys": [ratings]}}
    assert counted_answer(rated, measure) is None


def test_the_same_people_are_compared_with_mcnemar_s_test():
    yes = [("A", 1), ("B", 0)]
    people = [(f"P{i:02d}", c, a) for i in range(8) for c, a in yes]
    people += [("P08", "A", 0), ("P08", "B", 1), ("P09", "A", 1), ("P09", "B", 1)]
    result = answered(study(), people)
    [row] = result.tables["tests"].to_dict("records")
    assert row["test"].startswith("McNemar")
    assert row["finding"].startswith("Higher in A by 70 percentage points (95%")
    assert row["p_value"] == pytest.approx(sps.binomtest(8, 9).pvalue)
    assert row["effect"] == pytest.approx(0.7)
    assert "Share of “Yes”: A 90% (n=10); B 20% (n=10)." in result.summary
    [planned] = planned_analyses(study())
    assert planned["test"] == "McNemar's exact test (two-sided)"
    assert planned["effect"] == "Difference in shares"


def test_separate_groups_are_compared_with_fisher_s_test():
    protocol = study("between-subjects", tasks=1)
    people = [(f"P{i}", "A", int(i < 7)) for i in range(8)]
    people += [(f"Q{i}", "B", int(i < 2)) for i in range(8)]
    [row] = answered(protocol, people).tables["tests"].to_dict("records")
    assert row["test"].startswith("Fisher")
    assert row["p_value"] == pytest.approx(sps.fisher_exact([[7, 1], [2, 6]]).pvalue)
    assert planned_analyses(protocol)[0]["test"].startswith("Fisher")
    # Nobody answered otherwise: there is no odds ratio, and still something to say.
    everyone = [(name, condition, 1) for name, condition, _ in people]
    [row] = answered(protocol, everyone).tables["tests"].to_dict("records")
    assert row["finding"].startswith("No clear difference: the same share in both (95%")


def test_a_scale_beside_the_question_keeps_its_own_test():
    protocol = study()
    protocol["measures"] = [
        MEASURE,
        {**MEASURE, "id": "load", "construct": "workload", "instrument": "tlx"},
    ]
    question, scale = planned_analyses(protocol)
    assert question["test"] == "McNemar's exact test (two-sided)"
    assert question["effect"] == "Difference in shares"
    assert question["measures"] == [MEASURE["id"]]
    assert scale["test"] == "Wilcoxon signed-rank test (two-sided)"
    assert scale["effect"].endswith("also adjusted for session order")
    assert (scale["measures"], scale["outcomes"]) == (["load"], ["Workload"])


@pytest.mark.parametrize(("a", "b"), [(0.4, 0.7), (0.1, 0.6), (0, 0.5)])
def test_the_power_is_that_of_the_test_the_analysis_runs(a, b):
    """Every possible result, weighted by its chance and tested as the recipes do."""
    n = 9
    total = 0.0
    for x in range(n + 1):
        for y in range(n + 1):
            p = sps.fisher_exact([[x, n - x], [y, n - y]]).pvalue
            chance = sps.binom.pmf(x, n, a) * sps.binom.pmf(y, n, b)
            total += chance * (p < 0.05)
    assert fisher_power(n, a, b, 0.05) == pytest.approx(total)
    total = 0.0
    only_a, only_b = a * (1 - b), b * (1 - a)
    for x in range(n + 1):
        for y in range(n + 1 - x):
            rest = n - x - y
            first = [1.0] * x + [0.0] * y + [1.0] * rest
            second = [0.0] * x + [1.0] * y + [1.0] * rest
            p = paired_pass_rates(first, second, ("a", "b"), single=True).p
            chances = [only_a, only_b, 1 - only_a - only_b]
            total += sps.multinomial.pmf([x, y, rest], n, chances) * (p < 0.05)
    assert mcnemar_power(n, a, b, 0.05) == pytest.approx(total)


def test_a_plan_for_shares_holds_from_the_size_it_names():
    for test, design in [
        ("mcnemar", "within-subjects"),
        ("fisher", "between-subjects"),
    ]:
        plan = PlanInput(
            design=design, test=test, distribution="binary", share_a=0.4, share_b=0.7
        )
        result = plan_study(plan)
        n = result["required"]["nPerArm"]
        power = mcnemar_power if test == "mcnemar" else fisher_power
        assert all(power(m, 0.4, 0.7, 0.05) >= 0.8 for m in range(n, n + 30))
        assert power(n - (2 if test == "mcnemar" else 1), 0.4, 0.7, 0.05) < 0.8
        assert result["method"] == "analytic" and result["nullPower"] is None
        # From 40%, the smallest difference planned_n can show, in percentage points.
        smallest = result["sensitivity"][1]["smallestDetectableEffect"]
        found = power(
            result["sensitivity"][1]["totalN"] // (1 + (test == "fisher")),
            0.4,
            0.4 + smallest / 100,
            0.05,
        )
        assert found == pytest.approx(0.8, abs=0.01)


def test_shares_must_differ_and_belong_to_their_test():
    with pytest.raises(ValueError, match="two different shares"):
        PlanInput(
            design="within-subjects", test="mcnemar", distribution="binary"
        ).validate()
    with pytest.raises(ValueError, match="does not support"):
        PlanInput(design="within-subjects", test="mcnemar").validate()
    assert mcnemar_power(30, 0.5, 0.5, 0.05) < 0.05  # an exact test stays below alpha
