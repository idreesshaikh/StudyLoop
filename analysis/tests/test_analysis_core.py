"""Contract and honest-statistics tests."""

import analysis.recipes  # noqa: F401 - populate the registry
import pytest
from analysis.core import REGISTRY, Requires, recipe, validate_plan
from analysis.dataset import Dataset

from analysis import stats


def event(
    seq,
    type_,
    payload,
    session="S1",
    participant="P01",
    condition="ai-assisted",
    minute=0.0,
):
    h, m = divmod(int(minute), 60)
    sec = round((minute % 1) * 60, 3)
    return {
        "source": "studycode",
        "ts": f"2026-07-11T{10 + h:02d}:{m:02d}:{sec:06.3f}Z",
        "sessionId": session,
        "participantId": participant,
        "condition": condition,
        "type": type_,
        "seq": seq,
        "flags": [],
        "payload": payload,
    }


def metric_row(payload, session="S1", participant="P01", condition="ai-assisted"):
    return {
        "source": "metrics",
        "ts": "2026-07-11T11:00:00+00:00",
        "sessionId": session,
        "participantId": participant,
        "condition": condition,
        "type": "function_metrics",
        "seq": None,
        "flags": [],
        "payload": payload,
    }


def test_every_builtin_recipe_declares_the_full_contract():
    assert len(REGISTRY) >= 9
    for rec in REGISTRY.values():
        assert rec.id and rec.id == rec.id.lower()
        assert rec.answers, f"{rec.id} answers no RQ"
        assert all(a.startswith("RQ-") for a in rec.answers)
        assert (
            rec.requires.events
            or rec.requires.metrics
            or rec.id
            in {
                "control_arm_audit",
                "typed-measures",
                "mean-comparison",
                "correlation",
            }
        ), f"{rec.id} declares no data requirements"
        assert callable(rec.run)


def test_duplicate_recipe_ids_are_rejected():
    with pytest.raises(ValueError, match="duplicate"):
        recipe(id="fatigue-by-condition", answers=["RQ-P1"])(lambda d: None)


def test_requires_missing_names_the_missing_element():
    ds = Dataset(rows=[event(0, "fatigue_response", {"score": 3})])
    req = Requires(
        events=frozenset({"task_outcome"}),
        metrics=frozenset({"nesting_penalty"}),
    )
    missing = req.missing(ds)
    assert "event type 'task_outcome'" in missing
    assert "metric column 'nesting_penalty'" in missing


def test_validate_plan_fails_loudly_naming_missing_event_type():
    ds = Dataset(rows=[event(0, "fatigue_response", {"score": 3})])
    plan = [
        {"rq": "RQ-P1", "recipes": ["fatigue-by-condition"]},
        {"rq": "RQ-P5", "recipes": ["task-outcome-by-condition", "nonexistent"]},
    ]
    checks = {c.recipe_id: c for c in validate_plan(plan, ds)}
    assert checks["fatigue-by-condition"].ok
    failed = checks["task-outcome-by-condition"]
    assert not failed.ok
    assert "event type 'task_outcome'" in failed.describe()
    assert not checks["nonexistent"].known
    assert "UNKNOWN RECIPE" in checks["nonexistent"].describe()


def test_cliffs_delta_known_answers():
    assert stats.cliffs_delta([5, 6], [1, 2]) == 1.0
    assert stats.cliffs_delta([1, 2], [5, 6]) == -1.0
    assert stats.cliffs_delta([1, 2], [1, 2]) == 0.0


def test_wilcoxon_paired_known_answer_and_honest_line():
    res = stats.wilcoxon_paired([2, 2, 2, 2], [4, 5, 3, 6], labels=("a", "b"))
    assert res.p == pytest.approx(0.125)
    assert res.effect == pytest.approx(-1.0)
    line = res.line()
    assert "exact p=0.125" in line
    # The finding says which way, so no sign does.
    assert "2.5 higher in b" in line and "rank-biserial r=1.00" in line
    assert "a n=4, b n=4" in line
    assert "Small sample: the estimate is imprecise." in line


def test_mann_whitney_reports_effect_size_and_cells():
    res = stats.mann_whitney([5, 6, 7], [1, 2, 3], labels=("x", "y"))
    assert res.effect == 1.0
    assert res.n == {"x": 3, "y": 3}
    assert "Cliff's delta" in res.line()


def test_compare_people_pairs_within_subjects():
    values = {
        (f"P{i:02d}", cond): v
        for i, (a, b) in enumerate([(2, 4), (3, 5), (1, 4), (2, 3)], start=1)
        for cond, v in [("ai-assisted", a), ("unassisted", b)]
    }
    res, sentence = stats.compare_people(values, ("ai-assisted", "unassisted"), True)
    assert res.test.startswith("Wilcoxon signed-rank")
    assert res.effect == pytest.approx(-1.0)
    assert sentence.startswith("No clear difference: 2 higher in unassisted. Wilcoxon")


def test_independent_groups_leave_out_people_seen_in_both():
    values = {("P1", "a"): 1, ("P1", "b"): 2, ("P2", "a"): 3, ("P3", "b"): 4}
    people = stats.split_people(values, ("a", "b"), paired=False)
    assert (people.a, people.b, people.left_out) == ([3], [4], 1)
    assert "1 person is not in this test" in people.note
    paired = stats.split_people(values, ("a", "b"), paired=True)
    assert (paired.a, paired.b, paired.left_out) == ([1], [2], 2)


def test_paired_pass_rates_match_published_examples():
    # Fagerland et al. 2013 (doi 10.1186/1471-2288-13-91), Bentur data: 1 and 7
    # discordant pairs of 21; McNemar exact conditional p = 0.0703.
    a = [1.0] + [0.0] * 7 + [1.0] * 6 + [0.0] * 7
    b = [0.0] + [1.0] * 7 + [1.0] * 6 + [0.0] * 7
    res = stats.paired_pass_rates(a, b, ("a", "b"), single=True)
    assert res.test == "McNemar's test (exact, two-sided)"
    assert res.p == pytest.approx(0.0703, abs=5e-5)
    assert res.effect == pytest.approx(-6 / 21)
    # statpsych ci.prop.ps example: 26 and 4 discordant of 48 -> .44 [.2548, .6252].
    low, high = stats.paired_proportion_ci(26, 4, 48)
    assert (low, high) == pytest.approx((0.2548067, 0.6251933), abs=1e-7)


def test_dataset_separates_legs_and_discovers_requirements():
    ds = Dataset(
        rows=[
            event(0, "fatigue_response", {"score": 2}),
            metric_row({"file": "a.py", "function": "f", "nesting_penalty": 4}),
        ]
    )
    assert ds.event_types == {"fatigue_response"}
    assert "nesting_penalty" in ds.metric_columns
    assert "file" not in ds.metric_columns
    assert ds.conditions == ["ai-assisted"]
    assert len(ds.session_spans) == 1


def test_synthetic_label_is_not_a_static_metric():
    dataset = Dataset(rows=[metric_row({"lines": 12, "synthetic": True})])
    assert dataset.metric_columns == {"lines"}
    assert dataset.rows[0]["payload"]["synthetic"] is True


def test_dataset_preserves_exported_event_and_metric_identity():
    recorded_event = {
        **event(0, "task_outcome", {"passed": True, "taskId": "wrong"}),
        "source": "task-harness",
        "taskId": "42",
        "schemaVersion": 2,
    }
    recorded_metric = {
        **metric_row({"lines": 12, "taskId": "wrong", "schemaVersion": 1}),
        "taskId": "42",
        "schemaVersion": 2,
    }
    dataset = Dataset(rows=[recorded_event, recorded_metric])
    outcome = dataset.of_type("task_outcome").iloc[0]
    assert outcome["source"] == "task-harness"
    assert outcome["taskId"] == "42"
    assert outcome["schemaVersion"] == 2
    assert dataset.metrics.iloc[0]["taskId"] == "42"
    assert dataset.metrics.iloc[0]["schemaVersion"] == 2
    assert dataset.metric_columns == {"lines"}


def test_retained_payload_field_available_to_analysis():
    """Issue #39 (AC3): a payload field collected before a toggle change stays
    readable by analysis. of_type must expose the full payload, not a filtered
    subset, so retained telemetry remains usable for authorized analysis.
    """
    rows = [
        event(0, "edit_burst", {"charsAdded": 120, "origin": "ai"}),
        event(1, "edit_burst", {"charsAdded": 80, "origin": "human"}),
    ]
    bursts = Dataset(rows=rows).of_type("edit_burst")
    assert list(bursts["charsAdded"]) == [120, 80]
    assert set(bursts["origin"]) == {"ai", "human"}
    # Join keys survive alongside the payload fields.
    assert set(bursts["participantId"]) == {"P01"}
    assert set(bursts["condition"]) == {"ai-assisted"}
