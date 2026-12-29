"""Task-outcome harness (FR-INST-16)."""

from datetime import UTC, datetime, timedelta

import pytest
from agent_capture.events import SOURCE_HARNESS, Keys, study_event
from agent_capture.harness import Harness, run_pytest

PASSING = "def test_ok():\n    assert 1 + 1 == 2\n"
FAILING = "def test_bad():\n    assert False\n"


def _write(dir_, name, body):
    dir_.mkdir(parents=True, exist_ok=True)
    (dir_ / name).write_text(body)


def test_run_pytest_counts_pass_and_fail(tmp_path):
    _write(tmp_path, "test_a.py", PASSING)
    _write(tmp_path, "test_b.py", FAILING)
    result = run_pytest(tmp_path)
    assert result["passed"] == 1
    assert result["failed"] == 1
    assert result["total"] == 2


def test_missing_tests_dir_reports_not_ran(tmp_path):
    result = run_pytest(tmp_path / "nope")
    assert result == {"passed": 0, "failed": 0, "total": 0, "ran": False}


def test_harness_emits_failing_then_green_outcome(tmp_path):
    tests = tmp_path / "task-tests"
    _write(tests, "test_it.py", FAILING)

    class Clock:
        def __init__(self):
            self.t = datetime(2026, 7, 12, 10, 0, 0, tzinfo=UTC)

        def __call__(self):
            return self.t

    clock = Clock()
    start = clock()
    harness = Harness(
        Keys("P01", "ai-assisted", "S1"), tests, clock=clock, session_start=start
    )

    first = harness.run(trigger="save")
    assert first["source"] == SOURCE_HARNESS
    assert first["type"] == "task_outcome"
    assert first["payload"]["passed"] is False
    assert "firstGreenMs" not in first["payload"]

    clock.t += timedelta(minutes=30)
    (tests / "test_it.py").write_text(PASSING)
    green = harness.run(trigger="session-end")
    assert green["payload"]["passed"] is True
    assert green["payload"]["total"] == 1
    assert green["payload"]["firstGreenMs"] == 30 * 60 * 1000

    assert [first["seq"], green["seq"]] == [0, 1]


def test_first_green_is_sticky(tmp_path):
    """
    Once green, time-to-first-green stays pinned to the first pass even if a later run
    regresses.
    """
    tests = tmp_path / "task-tests"
    _write(tests, "test_it.py", PASSING)
    harness = Harness(Keys("P01", "ai-assisted", "S1"), tests)
    green = harness.run()
    assert green["payload"]["passed"] is True
    ttg = green["payload"]["firstGreenMs"]
    (tests / "test_it.py").write_text(FAILING)
    regressed = harness.run()
    assert regressed["payload"]["passed"] is False
    assert regressed["payload"]["firstGreenMs"] == ttg


def test_cli_runs_of_one_session_keep_seq_and_first_green(tmp_path):
    """
    The CLI builds a new Harness on every save and at session end. The state file
    carries the session's seq and first green moment from one run to the next, so
    ingest does not drop a later outcome as a duplicate of the first.
    """
    tests = tmp_path / "task-tests"
    _write(tests, "test_it.py", FAILING)
    start = datetime(2026, 7, 12, 10, 0, 0, tzinfo=UTC)
    now = [start + timedelta(minutes=5)]
    state = tmp_path / "harness-state.json"

    def cli_run():
        harness = Harness(
            Keys("P01", "ai-assisted", "S1"),
            tests,
            clock=lambda: now[0],
            session_start=start,
            state_file=state,
        )
        return harness.run(trigger="save")

    red = cli_run()
    now[0] += timedelta(minutes=25)
    (tests / "test_it.py").write_text(PASSING)
    green = cli_run()
    now[0] += timedelta(minutes=10)
    end = cli_run()
    assert [red["seq"], green["seq"], end["seq"]] == [0, 1, 2]
    assert green["payload"]["firstGreenMs"] == 30 * 60 * 1000
    assert end["payload"]["firstGreenMs"] == 30 * 60 * 1000


def test_another_sessions_state_is_not_carried_over(tmp_path):
    tests = tmp_path / "task-tests"
    _write(tests, "test_it.py", PASSING)
    state = tmp_path / "harness-state.json"
    Harness(Keys("P01", "ai-assisted", "S1"), tests, state_file=state).run()
    other = Harness(Keys("P02", "unassisted", "S2"), tests, state_file=state).run()
    assert other["seq"] == 0


def test_outcome_leaves_out_mono(tmp_path):
    """The harness has no monotonic session clock, and the Study Event schema has
    no negative mono: the field is left out."""
    tests = tmp_path / "task-tests"
    _write(tests, "test_it.py", PASSING)
    assert "mono" not in Harness(Keys("P01", "ai-assisted", "S1"), tests).run()


@pytest.mark.parametrize("value", [-1, float("nan"), float("inf"), float("-inf")])
def test_study_event_rejects_invalid_mono(value):
    with pytest.raises(ValueError, match="finite nonnegative"):
        study_event(
            Keys("P01", "ai-assisted", "S1", "T1"),
            source=SOURCE_HARNESS,
            seq=0,
            type="task_outcome",
            payload={},
            mono=value,
        )


@pytest.mark.parametrize(
    "payload", [{"value": float("nan")}, {"nested": [float("inf")]}]
)
def test_study_event_rejects_nonfinite_payload(payload):
    with pytest.raises(ValueError, match="finite JSON"):
        study_event(
            Keys("P01", "ai-assisted", "S1", "T1"),
            source=SOURCE_HARNESS,
            seq=0,
            type="task_outcome",
            payload=payload,
        )


def test_study_event_preserves_zero_and_omits_missing_mono():
    keys = Keys("P01", "ai-assisted", "S1", "T1")
    event = study_event(
        keys,
        source=SOURCE_HARNESS,
        seq=0,
        type="task_outcome",
        payload={},
        mono=0,
    )
    assert event["mono"] == 0
    assert "mono" not in study_event(
        keys,
        source=SOURCE_HARNESS,
        seq=1,
        type="task_outcome",
        payload={},
    )
