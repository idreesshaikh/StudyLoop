"""The frozen label scheme: passage roles and measure families.

A family groups measures that StudyLoop treats alike. Fifteen families
correspond to entries of the protocol's measure catalog; how StudyLoop captures
them follows from the catalog's ``instrument`` field, never from a model. The
other families are either declarable as protocol surveys or need external tools.
Changing a definition here changes the task: bump ``SCHEME_VERSION`` and relabel.
"""

from __future__ import annotations

from dataclasses import dataclass

from protocol.capture import RECORDERS
from protocol.measure_catalog import measure_catalog

SCHEME_VERSION = "measure-map-1"

ROLES: dict[str, str] = {
    "used": (
        "The paragraph describes a measure that this study itself collected or "
        "computed from its own participants or sessions."
    ),
    "discussed": (
        "The paragraph mentions measures only as background, related work, prior "
        "findings, recommendations or future work, not as something this study "
        "collected."
    ),
    "none": "The paragraph describes no measurement at all.",
}

# Instruments the catalog captures without a questionnaire.
AUTOMATIC_INSTRUMENTS = frozenset(
    {"studycode", "taskHarness", "agentCapture", "metrics"}
)

CAPTURE_STATUSES = (
    "automatic",  # StudyCode, the task harness, agent capture or code metrics
    "shipped_survey",  # a questionnaire StudyLoop ships
    "declarable_survey",  # a rating scale a researcher can declare in a protocol
    "external",  # needs a tool StudyLoop does not have, StudyGaze included
)


@dataclass(frozen=True)
class Family:
    id: str
    description: str
    catalog_ids: tuple[str, ...] = ()
    declarable: bool = False


FAMILIES: tuple[Family, ...] = (
    Family(
        "workload",
        "Workload or task load, e.g. NASA-TLX or its subscales (mental, temporal "
        "or physical demand, effort, frustration, perceived performance).",
        tuple(f"S{i}" for i in (1, 2, 3, 4, 5, 7, 8, 33, 34, 35, 36, 37, 39)),
    ),
    Family(
        "usability",
        "Usability of a tool rated with a usability scale such as SUS.",
        ("S9",),
    ),
    Family(
        "personality",
        "Personality traits, e.g. the Big Five (BFI-2).",
        tuple(f"S{i}" for i in range(11, 32)) + tuple(f"S{i}" for i in range(40, 46)),
    ),
    Family(
        "prior_experience",
        "Participants' prior programming or AI-tool experience or skill, from a "
        "background questionnaire or pre-test.",
        ("S10",),
    ),
    Family(
        "self_reported_comprehension",
        "Participants' own rating of how well they understood the code or task.",
        ("S6", "S38"),
    ),
    Family(
        "self_reported_ai_use",
        "Participants' own report of whether or how much they used AI, e.g. a "
        "manipulation check.",
        ("S32",),
    ),
    Family(
        "completion_time",
        "Time to complete a task or reach a milestone.",
        ("E1", "E14"),
    ),
    Family(
        "task_success",
        "Whether or how well the task was solved: tests passed, correctness, "
        "accuracy, or solution quality graded against a reference.",
        ("E2",),
    ),
    Family("fatigue", "Fatigue or tiredness.", ("E3",)),
    Family(
        "stuck_episodes",
        "Episodes in which participants were stuck or struggled.",
        ("E4",),
    ),
    Family(
        "paste_behaviour",
        "Copy-and-paste behaviour, e.g. how much code was pasted and from where.",
        ("E5",),
    ),
    Family(
        "navigation",
        "Navigation in the editor, e.g. file switching or context switches.",
        ("E6",),
    ),
    Family(
        "suggestion_acceptance",
        "Interactions with inline AI code suggestions: shown, accepted, rejected "
        "or acceptance rate.",
        ("E7", "E8"),
    ),
    Family(
        "ai_interaction_logs",
        "Logged interactions with a chat assistant or coding agent: prompts, turns, "
        "number of queries, conversation content.",
        ("E9", "E17", "E18"),
    ),
    Family(
        "code_quality",
        "Code quality computed from the code: complexity, static-analysis warnings, "
        "security vulnerabilities, maintainability.",
        ("E10",),
    ),
    Family(
        "trust_reliance",
        "Trust in or reliance on the AI tool, measured with a rating scale.",
        ("S46",),
        declarable=True,
    ),
    Family(
        "perceived_usefulness",
        "Perceived usefulness, satisfaction, preference, acceptance or attitudes "
        "toward the AI tool, measured with a rating scale.",
        declarable=True,
    ),
    Family(
        "self_assessment",
        "Other self-ratings about oneself or the work, e.g. confidence, "
        "self-efficacy or perceived productivity.",
        declarable=True,
    ),
    Family(
        "knowledge_test",
        "Learning or knowledge measured with a test or quiz scored for correctness.",
    ),
    Family(
        "qualitative_feedback",
        "Interviews, think-aloud, open-ended answers, observation or screen "
        "recordings analysed qualitatively.",
    ),
    Family(
        "physiological",
        "Eye tracking, EEG, heart rate or other physiological sensing.",
        ("E11", "E12", "E13", "E15", "E16"),
    ),
    Family("other_measure", "Any other measure not covered by the families above."),
)

FAMILY_IDS: tuple[str, ...] = tuple(f.id for f in FAMILIES)
_BY_ID = {f.id: f for f in FAMILIES}


def family(ident: str) -> Family:
    return _BY_ID[ident]


def capture_status(ident: str) -> str:
    """How StudyLoop can collect a family, derived from the measure catalog."""
    fam = _BY_ID[ident]
    if fam.catalog_ids:
        instruments = {
            row["instrument"]
            for row in measure_catalog()
            if row["id"] in set(fam.catalog_ids)
        }
        if instruments & AUTOMATIC_INSTRUMENTS:
            return "automatic"
        if instruments & set(RECORDERS):
            return "external"
        return "shipped_survey"
    return "declarable_survey" if fam.declarable else "external"


def catalog_family_index() -> dict[str, str]:
    """Catalog id -> family id, for mapping the alias matcher onto families."""
    return {cid: f.id for f in FAMILIES for cid in f.catalog_ids}
