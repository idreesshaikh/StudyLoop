"""
paired-nonparametric and two-group-nonparametric  -  the time to the first passing test,
compared for the same people and for separate groups.
"""

from __future__ import annotations

from analysis.core import RecipeResult, recipe
from analysis.dataset import Dataset
from analysis.recipes._common import compare_first_pass

QUESTIONS = ["RQ-F3", "RQ-P1", "RQ-P2", "RQ-P3", "RQ-P4"]


@recipe(
    id="paired-nonparametric",
    answers=QUESTIONS,
    requires_events=["task_outcome"],
    requires_metrics=[],
    title="Time to the first passing test, same people (rank tests)",
)
def same_people(dataset: Dataset) -> RecipeResult:
    return compare_first_pass(dataset, paired=True)


@recipe(
    id="two-group-nonparametric",
    answers=QUESTIONS,
    requires_events=["task_outcome"],
    requires_metrics=[],
    title="Time to the first passing test, separate groups (rank tests)",
)
def separate_groups(dataset: Dataset) -> RecipeResult:
    return compare_first_pass(dataset, paired=False)
