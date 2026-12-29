"""Counterbalanced assignment: who does which task, under which condition."""

from __future__ import annotations

from collections import Counter
from itertools import pairwise

import pytest
from protocol.assignment import (
    IMPLICIT_TASK_ID,
    arms,
    assign,
    combined,
    cycle_length,
    existing_groups,
    planned_numbers,
    sessions_given,
    sessions_per_participant,
    tasks_of,
    validity_threats,
)
from protocol.errors import ProtocolError


def _protocol(**over) -> dict:
    base = {
        "conditions": ["ai-assisted", "unassisted"],
        "participants": {
            "planned": 12,
            "design": "within-subjects",
            "counterbalanced": True,
        },
        "tasks": [
            {"id": "refactor", "title": "Refactor"},
            {"id": "bugfix", "title": "Fix a bug"},
        ],
        "session": {"durationMinutes": 45, "taskDescription": "maintenance work"},
    }
    base.update(over)
    return base


def _cohort(protocol: dict, n: int) -> list[list]:
    return [assign(protocol, i) for i in range(n)]


def test_within_subject_schedule_balances_tasks_and_condition_order():
    """The confound this engine exists to prevent."""
    protocol = _protocol()
    cohort = _cohort(protocol, 4)
    blocks = [b for seq in cohort for b in seq]
    pairings = Counter((b.condition, b.task_id) for b in blocks)
    assert len(pairings) == 4, f"some pairing never happens: {pairings}"
    assert len(set(pairings.values())) == 1, f"unbalanced: {pairings}"
    assert Counter(seq[0].condition for seq in cohort) == {
        "ai-assisted": 2,
        "unassisted": 2,
    }
    for index, seq in enumerate(cohort):
        assert {block.condition for block in seq} == {"ai-assisted", "unassisted"}
        assert [block.index for block in seq] == [0, 1]
        assert assign(protocol, index) == seq
    # Balanced per condition, but each task always lands at the same position.
    assert len({seq[0].task_id for seq in cohort}) == 1
    (threat,) = validity_threats(protocol)
    assert "tied to the session order" in threat


def test_an_odd_number_of_tasks_frees_tasks_from_positions():
    protocol = _protocol(
        tasks=[{"id": f"t{i}", "title": f"T{i}", "description": ""} for i in range(3)]
    )
    assert validity_threats(protocol) == []
    assert len({seq[0].task_id for seq in _cohort(protocol, 6)}) == 3


def test_between_subjects_participants_meet_exactly_one_condition():
    protocol = _protocol(
        participants={
            "planned": 12,
            "design": "between-subjects",
            "counterbalanced": True,
        }
    )
    for seq in _cohort(protocol, 4):
        assert len({b.condition for b in seq}) == 1
    firsts = Counter(seq[0].condition for seq in _cohort(protocol, 4))
    assert set(firsts.values()) == {2}, firsts


def test_parallel_assignment_can_pin_a_persisted_randomized_condition():
    protocol = _protocol(
        participants={
            "planned": 12,
            "design": "between-subjects",
            "counterbalanced": True,
        }
    )
    for index in range(4):
        blocks = assign(protocol, index, between_condition="unassisted")
        assert blocks
        assert {block.condition for block in blocks} == {"unassisted"}

    # Existing preview/simulation callers keep their deterministic schedule.
    assert assign(protocol, 0)[0].condition == "ai-assisted"
    assert assign(protocol, 1)[0].condition == "unassisted"


def test_pinned_assignment_rejects_unknown_or_within_subjects_condition():
    between = _protocol(
        participants={
            "planned": 12,
            "design": "between-subjects",
            "counterbalanced": True,
        }
    )
    with pytest.raises(ProtocolError, match="not declared"):
        assign(between, 0, between_condition="control")
    with pytest.raises(ProtocolError, match="within-subjects"):
        assign(_protocol(), 0, between_condition="ai-assisted")


def test_uncounterbalanced_gives_everyone_the_same_order():
    """
    Not a bug: a researcher who declares counterbalanced=false has chosen a fixed order,
    and the engine records that choice rather than overriding it.
    """
    protocol = _protocol(
        participants={
            "planned": 12,
            "design": "within-subjects",
            "counterbalanced": False,
        }
    )
    orders = {tuple(b.condition for b in seq) for seq in _cohort(protocol, 4)}
    assert len(orders) == 1
    assert any("same order" in threat for threat in validity_threats(protocol))


def test_a_negative_participant_index_is_refused():
    with pytest.raises(ProtocolError):
        assign(_protocol(), -1)


def test_a_protocol_with_no_conditions_is_refused():
    with pytest.raises(ProtocolError):
        assign(_protocol(conditions=[]), 0)


def test_a_protocol_without_declared_tasks_still_assigns():
    """Tasks are optional (schema v5)."""
    protocol = _protocol()
    del protocol["tasks"]
    assert [t["id"] for t in tasks_of(protocol)] == [IMPLICIT_TASK_ID]
    assert tasks_of(protocol)[0]["description"] == "maintenance work"
    for seq in _cohort(protocol, 2):
        assert {b.task_id for b in seq} == {IMPLICIT_TASK_ID}


def test_a_task_restricted_to_one_condition_is_never_assigned_elsewhere():
    protocol = _protocol(
        tasks=[
            {"id": "pair", "title": "Pair", "conditions": ["ai-assisted"]},
            {"id": "solo", "title": "Solo"},
        ]
    )
    for seq in _cohort(protocol, 4):
        for block in seq:
            if block.task_id == "pair":
                assert block.condition == "ai-assisted"


def test_a_condition_with_no_eligible_task_fails_instead_of_assigning_any_task():
    protocol = _protocol(
        participants={
            "planned": 12,
            "design": "between-subjects",
            "counterbalanced": False,
        },
        tasks=[{"id": "control-only", "conditions": ["ai-assisted"]}],
    )
    with pytest.raises(ProtocolError, match="no task that can run"):
        assign(protocol, 0, between_condition="unassisted")


def test_fewer_tasks_than_conditions_is_called_out():
    """
    Not invalid  -  a study can be internally consistent and still be weakened by a
    choice that is easy to miss until the data is in.
    """
    protocol = _protocol(tasks=[{"id": "only", "title": "Only"}])
    assert any("repeat a task" in t for t in validity_threats(protocol))


def test_a_condition_restricted_task_is_called_out_as_partly_confounded():
    protocol = _protocol(
        tasks=[
            {"id": "pair", "title": "Pair", "conditions": ["ai-assisted"]},
            {"id": "solo", "title": "Solo"},
        ]
    )
    assert any("difference between tasks" in t for t in validity_threats(protocol))


def test_a_one_condition_study_gets_no_order_or_task_warnings():
    for counterbalanced in (True, False):
        protocol = _protocol(
            conditions=["ai-assisted"],
            tasks=[],
            participants={
                "planned": 12,
                "design": "within-subjects",
                "counterbalanced": counterbalanced,
            },
        )
        assert validity_threats(protocol) == []


def _balanced(conditions: int, tasks: int, each: int = 1, **over) -> dict:
    return _protocol(
        protocolVersion=7,
        conditions=[f"c{i}" for i in range(conditions)],
        tasks=[{"id": f"t{i}", "title": f"T{i}"} for i in range(tasks)],
        participants={
            "planned": 12,
            "design": "within-subjects",
            "counterbalanced": True,
            **({"tasksPerCondition": each} if each > 1 else {}),
            **over,
        },
    )


@pytest.mark.parametrize(
    ("conditions", "tasks", "each"),
    [(2, 2, 1), (3, 3, 1), (4, 4, 1), (5, 5, 1), (2, 4, 2), (2, 3, 1), (4, 6, 1)],
)
def test_protocol_7_frees_tasks_from_positions(conditions, tasks, each):
    protocol = _balanced(conditions, tasks, each)
    cohort = _cohort(protocol, cycle_length(protocol))
    for pair in (
        lambda b: (b.condition, b.index),
        lambda b: (b.task_id, b.index),
        lambda b: (b.condition, b.task_id),
    ):
        counts = Counter(pair(b) for seq in cohort for b in seq)
        assert len(set(counts.values())) == 1, counts
    assert len({(b.task_id, b.index) for seq in cohort for b in seq}) == (
        tasks * conditions * each
    )
    for seq in cohort:
        assert len({b.task_id for b in seq}) == len(seq), "nobody repeats a task"
        assert set(Counter(b.condition for b in seq).values()) == {each}
    assert not any("tied" in w for w in validity_threats(protocol))


@pytest.mark.parametrize("conditions", [2, 3, 4, 5, 6])
def test_protocol_7_balances_which_condition_follows_which(conditions):
    protocol = _balanced(conditions, conditions)
    follows = Counter(
        (a.condition, b.condition)
        for seq in _cohort(protocol, cycle_length(protocol))
        for a, b in pairwise(seq)
    )
    assert len(follows) == conditions * (conditions - 1)
    assert len(set(follows.values())) == 1


def test_older_protocols_keep_the_schedule_their_participants_have():
    for version in (5, 6):
        protocol = {**_balanced(2, 2), "protocolVersion": version}
        assert {seq[0].task_id for seq in _cohort(protocol, 8)} == {"t0"}
        assert cycle_length(protocol) == 2


def test_protocol_7_matches_tasks_that_run_in_some_conditions():
    protocol = _balanced(2, 2)
    protocol["tasks"][0]["conditions"] = ["c0"]
    for seq in _cohort(protocol, cycle_length(protocol)):
        assert {b.condition: b.task_id for b in seq} == {"c0": "t0", "c1": "t1"}


def test_too_few_tasks_are_repeated_and_said():
    protocol = _balanced(2, 3, each=2)
    assert [len(seq) for seq in _cohort(protocol, 4)] == [4] * 4
    assert any("Describe 4 tasks" in t for t in validity_threats(protocol))


@pytest.mark.parametrize("counterbalanced", [True, False])
def test_between_subjects_can_do_some_of_the_tasks(counterbalanced):
    """A fixed order would give everyone the first ones, and nobody the others."""
    protocol = _balanced(
        2, 6, each=2, design="between-subjects", counterbalanced=counterbalanced
    )
    assert cycle_length(protocol) == 12
    seqs = [assign(protocol, i, between_condition="c1") for i in range(12)]
    assert {len(seq) for seq in seqs} == {2} == {sessions_per_participant(protocol)}
    assert set(Counter(b.task_id for seq in seqs for b in seq).values()) == {4}


def test_a_fixed_order_of_all_tasks_is_the_listed_one():
    protocol = _balanced(1, 3, design="between-subjects", counterbalanced=False)
    assert cycle_length(protocol) == 1
    for seq in _cohort(protocol, 4):
        assert [block.task_id for block in seq] == ["t0", "t1", "t2"]


def test_a_fixed_condition_order_still_varies_the_tasks():
    protocol = _balanced(2, 2, counterbalanced=False)
    cohort = _cohort(protocol, 2)
    assert [[b.condition for b in seq] for seq in cohort] == [["c0", "c1"]] * 2
    assert {seq[0].task_id for seq in cohort} == {"t0", "t1"}


GROUPS = {
    "Novices": ["Old + Novices", "New + Novices"],
    "Experts": ["Old + Experts", "New + Experts"],
}


def _mixed(**participants) -> dict:
    """Everyone tries both versions; each person is a novice or an expert."""
    people = {
        "planned": 48,
        "design": "within-subjects",
        "counterbalanced": True,
        "secondFactor": "between-subjects",
        **participants,
    }
    factors = [["Old", "New"], ["Novices", "Experts"]]
    return _protocol(
        protocolVersion=7,
        conditions=combined(factors),
        factors=factors,
        participants=people,
    )


def test_each_group_is_balanced_on_its_own():
    protocol = _mixed()
    assert arms(protocol) == GROUPS
    assert cycle_length(protocol) == 8 and sessions_per_participant(protocol) == 2
    cohort = _cohort(protocol, 8)
    for own in GROUPS.values():
        group = [seq for seq in cohort if {b.condition for b in seq} == set(own)]
        assert len(group) == 4
        for pair in (
            lambda b: (b.condition, b.index),
            lambda b: (b.task_id, b.index),
            lambda b: (b.condition, b.task_id),
        ):
            counts = Counter(pair(b) for seq in group for b in seq)
            assert set(counts.values()) == {2} and len(counts) == 4
    assert validity_threats(protocol) == []


def test_a_persons_group_decides_their_conditions_and_not_their_turn():
    protocol = _mixed(groups=True)
    assert existing_groups(protocol) == ["Novices", "Experts"]
    assert existing_groups(_mixed()) == existing_groups(_protocol()) == []
    for index in range(8):
        for own in GROUPS.values():
            [first, second] = sessions_given(protocol, index, own[0])
            assert {first.condition, second.condition} == set(own)
            assert sessions_given(protocol, index, own[1]) == [first, second]
        shown = [
            sessions_given(protocol, index, c)[0].task_id for c, _ in GROUPS.values()
        ]
        assert len(set(shown)) == 1


def test_a_group_still_needs_a_task_for_each_version():
    protocol = _mixed()
    protocol["tasks"] = protocol["tasks"][:1]
    assert any("Describe 2 tasks" in t for t in validity_threats(protocol))


def test_each_place_has_numbers_of_its_own():
    def numbers(planned, *places):
        people = {"planned": planned, **({"places": places} if places else {})}
        return planned_numbers({"participants": people})

    assert numbers(3) == numbers(3, "Hamburg") == [1, 2, 3]
    assert numbers(5, "Hamburg", "Christchurch") == [1, 2, 3, 51, 52]
    many = numbers(100, "Hamburg", "Christchurch")
    assert many == [*range(1, 51), *range(101, 151)]
    # They stay below the pilots' numbers, and nobody has one twice.
    most = numbers(1000, *"abcdefghijkl")
    assert max(most) < 901
    assert len(set(most)) == len(most)
    assert numbers(1000) == list(range(1, 901))
