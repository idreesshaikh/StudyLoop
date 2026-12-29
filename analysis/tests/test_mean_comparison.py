import numpy as np
import pytest
from analysis.dataset import Dataset
from analysis.recipes.mean_comparison import run
from scipy import stats


def protocol(design):
    return {
        "protocolVersion": 6,
        "conditions": ["a", "b"],
        "participants": {"design": design},
        "measures": [
            {
                "id": "time",
                "instrument": "taskHarness",
                "fields": ["task_outcome.firstGreenMs"],
                "analysisRecipe": "mean-comparison",
            }
        ],
    }


def rows(a, b, paired):
    result = []
    for c, values in [("a", a), ("b", b)]:
        for i, value in enumerate(values):
            pid = f"P{i}" if paired else f"{c}{i}"
            result.append(
                {
                    "sessionId": f"{c}-{pid}",
                    "source": "task-harness",
                    # Even participants meet a first, odd ones b.
                    "ts": f"2026-07-11T{9 + 2 * ((c == 'b') ^ (i % 2 == 1))}:00:00Z",
                    "seq": 0,
                    "participantId": pid,
                    "condition": c,
                    "type": "task_outcome",
                    "payload": {"firstGreenMs": value},
                }
            )
    return result


@pytest.mark.parametrize("paired", [True, False])
def test_fixed_mean_recipe_matches_the_test_the_planner_names(paired):
    a = [10, 12, 9, 14, 13, 11]
    b = [17, 14, 16, 19, 15, 20]
    design = "within-subjects" if paired else "between-subjects"
    result = run(Dataset(rows(a, b, paired), meta={"protocol": protocol(design)}))
    record = result.tables["tests"].iloc[0]
    expected = (
        stats.ttest_rel(a, b) if paired else stats.ttest_ind(a, b, equal_var=True)
    )
    assert record["p_value"] == pytest.approx(expected.pvalue)
    assert record["statistic"] == pytest.approx(expected.statistic)
    assert record["test"] == ("paired-t" if paired else "two-sample-t")


def test_researcher_exclusion_removes_whole_sessions_from_mean_analysis():
    events = rows([10, 12, 9], [17, 14, 16], False)
    events[0]["pilot"] = True
    events[-1]["inclusionDecision"] = "exclude"
    result = run(Dataset(events, meta={"protocol": protocol("between-subjects")}))
    assert result.tables["tests"].iloc[0]["n"] == 4


MINUTE = 60_000
A = [31.0, 38.0, 29.0, 24.0, 35.0, 27.0]
B = [22.0, 30.0, 27.0, 19.0, 21.0, 26.0]


def _run(a, b, design, **measure):
    proto = protocol(design)
    proto["measures"][0] |= {"construct": "Time to first passing test", **measure}
    events = rows(
        [v and v * MINUTE for v in a],
        [v and v * MINUTE for v in b],
        design == "within-subjects",
    )
    for event in events:  # a session that never passed carries no time
        if event["payload"]["firstGreenMs"] is None:
            event["payload"] = {"passed": False}
    return run(Dataset(events, meta={"protocol": proto}))


def test_paired_difference_and_interval_match_a_hand_computation():
    result = _run(A, B, "within-subjects")
    row = result.tables["tests"].iloc[0]
    diffs = [x - y for x, y in zip(A, B, strict=True)]
    mean = sum(diffs) / 6
    sd = (sum((d - mean) ** 2 for d in diffs) / 5) ** 0.5
    margin = 2.570582 * sd / 6**0.5  # t(0.975, 5) from a printed table
    assert row["difference"] == pytest.approx(mean) == pytest.approx(6.5)
    assert row["ci_low"] == pytest.approx(mean - margin, abs=1e-5)
    assert row["ci_high"] == pytest.approx(mean + margin, abs=1e-5)
    assert (row["mean_a"], row["mean_b"]) == pytest.approx((184 / 6, 145 / 6))
    assert (row["n"], row["unit"], row["ci_level"]) == (6, "minutes", 0.95)
    assert "a minus b: +6.5 minutes, 95% CI [+1.413, +11.59]" in result.summary
    assert "n=6 pairs" in result.summary


def test_two_group_interval_is_the_pooled_test_s_own():
    row = _run(A, B[:5], "between-subjects").tables["tests"].iloc[0]
    means = sum(A) / 6, sum(B[:5]) / 5
    pooled = (
        sum((x - means[0]) ** 2 for x in A) + sum((x - means[1]) ** 2 for x in B[:5])
    ) / 9
    margin = 2.262157 * (pooled * (1 / 6 + 1 / 5)) ** 0.5  # t(0.975, 9)
    assert row["difference"] == pytest.approx(means[0] - means[1])
    assert row["ci_low"] == pytest.approx(means[0] - means[1] - margin, abs=1e-5)
    assert row["ci_high"] == pytest.approx(means[0] - means[1] + margin, abs=1e-5)
    # The interval excludes zero exactly when the reported p is below 0.05.
    assert (row["ci_low"] > 0) == (row["p_value"] < 0.05)
    assert (row["n_a"], row["n_b"], row["n"]) == (6, 5, 11)


def test_log_outcomes_report_a_ratio_of_geometric_means():
    result = _run(A, B, "within-subjects", analysisScale="log")
    row = result.tables["tests"].iloc[0]
    geometric = [stats.gmean(A), stats.gmean(B)]
    logs = stats.ttest_rel(np.log(A), np.log(B)).confidence_interval(0.95)
    assert (row["mean_a"], row["mean_b"]) == pytest.approx(geometric)
    assert row["ratio"] == pytest.approx(geometric[0] / geometric[1])
    assert row["ratio_ci_low"] == pytest.approx(np.exp(logs.low))
    assert row["ratio_ci_high"] == pytest.approx(np.exp(logs.high))
    assert "a over b, ratio" in result.summary and "minus" not in result.summary


def test_crossover_adds_the_order_adjusted_difference():
    row = _run(A, B, "within-subjects").tables["tests"].iloc[0]
    a_first = [A[i] - B[i] for i in (0, 2, 4)]  # first minus second session
    b_first = [B[i] - A[i] for i in (1, 3, 5)]
    expected = stats.ttest_ind(a_first, b_first)
    interval = expected.confidence_interval(0.95)
    assert row["order_adjusted_effect"] == pytest.approx(
        (np.mean(a_first) - np.mean(b_first)) / 2
    )
    assert row["order_adjusted_p_value"] == pytest.approx(expected.pvalue)
    assert row["order_adjusted_ci_low"] == pytest.approx(interval.low / 2)
    assert row["order_adjusted_ci_high"] == pytest.approx(interval.high / 2)
    assert (row["n_a_first"], row["n_b_first"]) == (3, 3)
    assert "order_adjusted_effect" not in _run(A, B, "between-subjects").tables["tests"]


def test_ancova_difference_matches_the_residualised_regression():
    """Frisch-Waugh: regressing both sides on the covariate gives the same slope."""
    proto = protocol("between-subjects")
    proto["covariate"] = {"field": "pre.score", "instrument": "pre"}
    pre = [3.0, 5.0, 2.0, 1.0, 4.0, 2.0, 2.0, 4.0, 3.0, 1.0, 2.0, 5.0]
    events = rows([v * MINUTE for v in A], [v * MINUTE for v in B], False)
    for event, score in zip(list(events), pre, strict=True):
        events.append({**event, "type": "pre", "payload": {"score": score}})
    row = run(Dataset(events, meta={"protocol": proto})).tables["tests"].iloc[0]
    y, group = np.array(A + B), np.array([1.0] * 6 + [0.0] * 6)

    def residual(v):
        fit = stats.linregress(pre, v)
        return v - fit.intercept - fit.slope * np.array(pre)

    ry, rg = residual(y), residual(group)
    slope = (rg @ ry) / (rg @ rg)
    se = np.sqrt(((ry - slope * rg) ** 2).sum() / 9 / (rg @ rg))
    assert row["test"] == "ancova"
    assert row["difference"] == pytest.approx(slope)
    assert row["ci_low"] == pytest.approx(slope - 2.262157 * se, abs=1e-5)
    assert row["ci_high"] == pytest.approx(slope + 2.262157 * se, abs=1e-5)
    assert row["statistic"] == pytest.approx(slope / se)

    # Without pre-task values there is no test, however many people passed.
    summary = run(Dataset(events[:12], meta={"protocol": proto})).summary
    assert (
        "a value and a pre-task value, or those do not vary (a n=0, b n=0)" in summary
    )


def test_sessions_that_never_passed_are_counted_per_condition():
    result = _run([31, 38, 29], [22, 30, 27, None, None], "between-subjects")
    assert result.tables["tests"].iloc[0]["n"] == 6
    assert "Sessions with no passing run: a 0 of 3, b 2 of 5." in result.summary
    assert "they are not in this test" in result.summary


def test_a_condition_nobody_finished_says_why_there_is_no_test():
    result = _run([31, 38, 29], [None, None, None], "between-subjects")
    assert result.tables["tests"].empty
    assert "no test, there are too few people with a value (a n=3, b n=0)" in (
        result.summary
    )
    assert "a 0 of 3, b 3 of 3" in result.summary
