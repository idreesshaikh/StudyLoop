"""HTTP request models for the study service.

Keeping the wire models in one place makes the boundary between the API
controller layer and the domain services visible.  These classes describe
transport only; validation and persistence stay in the service modules.
"""

import math
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, Field, field_validator


def _unicode_text(value: str) -> str:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError("Text must contain valid Unicode characters.") from exc
    return value


UnicodeText = Annotated[str, AfterValidator(_unicode_text)]


def _require_finite_json_numbers(value: object) -> None:
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("Event payload numbers must be finite.")
    if isinstance(value, dict):
        for nested in value.values():
            _require_finite_json_numbers(nested)
    elif isinstance(value, list):
        for nested in value:
            _require_finite_json_numbers(nested)


class StudyEventIn(BaseModel):
    """One event submitted by StudyCode or an optional external producer."""

    sessionId: str = Field(min_length=1)
    # Both are stored as 32-bit integers.
    seq: int = Field(ge=0, lt=2**31, strict=True)
    v: int = Field(default=-1, ge=-(2**31), lt=2**31, strict=True)
    ts: str = ""
    mono: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    participantId: str = ""
    condition: str = ""
    taskId: str = ""
    type: str = ""
    payload: dict = Field(default_factory=dict)
    source: str = ""

    @field_validator("payload")
    @classmethod
    def finite_payload(cls, value: dict) -> dict:
        _require_finite_json_numbers(value)
        return value


class EventBatch(BaseModel):
    """The event ingest envelope; a bare event array is also accepted."""

    source: str = ""
    events: list[StudyEventIn]


class RecipeRunIn(BaseModel):
    """One recipe run recorded by the analysis runner."""

    recipeId: str
    status: str = "ok"
    answers: list[str] = Field(default_factory=list)
    note: str = ""


class PaperIngestIn(BaseModel):
    """One paper identifier submitted to the literature service."""

    arxivId: str = ""
    doi: str = ""


class PaperLinksIn(BaseModel):
    """Replacement links from a paper to protocol elements."""

    targets: list[str] = Field(default_factory=list)


class FromGraphIn(BaseModel):
    """Add a paper whose metadata is already warm in the study graph."""

    ref: str


class ConversationTurnIn(BaseModel):
    """One researcher turn in the design conversation."""

    text: UnicodeText
    author: UnicodeText = "Researcher"
    # A streamed request can be retried through the blocking endpoint.  Reusing
    # this key keeps that retry idempotent.
    requestId: UnicodeText | None = None

    @field_validator("text")
    @classmethod
    def nonblank_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Write a message before sending.")
        return value


class MoveDecisionIn(BaseModel):
    """Undo a change to the plan ("rejected"), or make it again ("accepted")."""

    status: Literal["accepted", "rejected"]
    decidedBy: str = "Researcher"


class ApproveIn(BaseModel):
    """Apply one compiled diff."""

    compilationId: str
    approvedBy: str = "Researcher"
    rationale: str = ""


class ManualTaskEdit(BaseModel):
    """A task row in the complete task list submitted by the manual editor."""

    id: str | None = Field(default=None, min_length=1, max_length=48)
    title: UnicodeText = Field(default="", max_length=80)
    description: UnicodeText = Field(min_length=8, max_length=5000)
    minutes: int | None = Field(default=None, ge=1, le=1440)
    materials: UnicodeText = Field(default="", max_length=600)
    version: UnicodeText = Field(default="", max_length=120)
    # The questionnaires that are asked with this task and not with every one.
    questionnaires: list[str] = Field(default_factory=list, max_length=20)


#: The scores of a few questionnaires are quickly twenty measures.
_MEASURES = 30


class QuickProtocolIn(BaseModel):
    """The bounded no-chat path to a study plan."""

    title: UnicodeText = Field(min_length=3, max_length=160)
    researchQuestions: list[UnicodeText] = Field(min_length=1, max_length=6)
    design: Literal["within-subjects", "between-subjects"]
    conditions: list[UnicodeText] = Field(min_length=2, max_length=2)
    participantDescription: UnicodeText = Field(min_length=2, max_length=240)
    plannedParticipants: int = Field(ge=4, le=1000)
    taskDescription: UnicodeText = Field(min_length=8, max_length=5000)
    taskEdits: list["ManualTaskEdit"] | None = Field(
        default=None, min_length=1, max_length=12
    )
    additionalTaskDescription: UnicodeText = Field(default="", max_length=5000)
    additionalTaskMinutes: int | None = Field(default=None, ge=1, le=1440)
    sessionMinutes: int = Field(ge=15, le=1440)
    measures: list[UnicodeText] = Field(min_length=1, max_length=_MEASURES)
    measureIds: list[UnicodeText] = Field(default_factory=list, max_length=_MEASURES)
    existingMeasureIds: list[UnicodeText] = Field(
        default_factory=list, max_length=_MEASURES
    )
    typedMeasures: bool = False
    # The research question each measure answers, by the measure's id and the
    # question's place in the list. Not sent for a measure: keep the draft's.
    measureQuestions: dict[str, Annotated[int, Field(ge=0, le=5)]] = Field(
        default_factory=dict, max_length=_MEASURES
    )
    counterbalanced: bool = True
    # How many tasks each person does under each condition. None: one per
    # condition within subjects, every task between. Not sent: keep the draft's.
    tasksPerCondition: int | None = Field(default=None, ge=1, le=12)
    # The conditions are groups people belong to already. Not sent: keep the draft's.
    groups: bool | None = None
    # What StudyGaze records besides StudyLoop's instruments. Not sent: keep the
    # draft's. Empty: nothing.
    recorders: list[Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{1,39}$")]] | None = (
        Field(default=None, max_length=12)
    )
    # Whether participants work with StudyCode, which also shows the questionnaires
    # and runs the task tests. Without it, StudyGaze shows the questionnaires. Not
    # sent: keep the draft's.
    studyCode: bool | None = None


class AiRuleIn(BaseModel):
    """What one condition may use, and how that rule is kept and checked."""

    allowedTools: list[UnicodeText] = Field(default_factory=list, max_length=300)
    enforcement: list[
        Literal[
            "none", "instruction", "locked-environment", "screen-recording", "proctor"
        ]
    ] = Field(min_length=1, max_length=5)
    verification: list[
        Literal[
            "none",
            "self-report",
            "ide-telemetry",
            "agent-hooks",
            "screen-recording",
            "proctor",
        ]
    ] = Field(min_length=1, max_length=6)


class AiAccessIn(BaseModel):
    """The form's AI rules; whether a condition allows AI is ``controlConditions``."""

    conditions: dict[UnicodeText, AiRuleIn] = Field(min_length=1, max_length=12)
    deviationStrategy: Literal["itt", "exclusion", "per-protocol", "as-treated"]
    # Not sent: keep the draft's value.
    sensitivityAnalysis: bool | None = None


class StatementAnswersIn(BaseModel):
    """The scale of a study's own statements; empty words are the usual ones."""

    model_config = {"extra": "forbid"}
    points: Literal[2, 5, 7, 9] = 7
    low: UnicodeText = Field(default="", max_length=40)
    high: UnicodeText = Field(default="", max_length=40)


class ResultIn(BaseModel):
    """Something the researcher enters for each session. 1 as the highest number asks
    whether it happened, yes or no."""

    model_config = {"extra": "forbid"}
    name: UnicodeText = Field(min_length=1, max_length=80)
    highest: int = Field(default=1, ge=1, le=100_000)


class ManualProtocolIn(QuickProtocolIn):
    """The manual editor's plan, which keeps every condition the protocol has."""

    conditions: list[UnicodeText] = Field(min_length=1, max_length=12)
    # The two levels of each of two factors, when the conditions are their four
    # combinations. Not sent: keep the draft's. Empty: the conditions stand alone.
    factors: (
        list[
            Annotated[
                list[Annotated[UnicodeText, Field(min_length=1, max_length=38)]],
                Field(min_length=2, max_length=2),
            ]
        ]
        | None
    ) = Field(default=None, max_length=2)
    # With two factors: each person has one level of the second. ``groups`` says whether
    # they belong to it already. Without it, everyone does all four combinations.
    secondFactor: Literal["between-subjects"] | None = None
    #: With two factors, the answer the conclusion rests on, or all three alike.
    mainAnswer: Literal["interaction", "first", "second", "all"] | None = None
    # The measure the conclusion rests on, by its id or name. Not sent: keep the
    # draft's. Empty: none is named.
    mainMeasure: UnicodeText | None = Field(default=None, max_length=300)
    # With one condition: whether each other measure is related to the main one. Not
    # sent: keep the draft's choice.
    relate: bool | None = None
    # For each field of ``conditions``, the name it held when the form opened
    # (None for a field added since), so renames follow the field, not the name.
    conditionsFrom: list[UnicodeText | None] | None = Field(default=None, max_length=12)
    # For each research question, the id it had when the form opened (None for
    # one added since), so a reworded question keeps its analysis.
    questionsFrom: list[UnicodeText | None] | None = Field(default=None, max_length=6)
    # The conditions in which participants work without AI. None keeps the
    # draft's current choice.
    controlConditions: list[UnicodeText] | None = Field(default=None, max_length=12)
    # Which AI tools each condition may use and how that is checked. Not sent:
    # keep the draft's rules. None: the study has none.
    aiAccess: AiAccessIn | None = None
    # Everything participants are asked, as the protocol states it. Not sent: keep the
    # draft's. What a chosen measure needs is added from the library.
    questionnaires: list[dict] | None = Field(default=None, max_length=20)
    # What participants answer after each session, in the study's own words, all
    # on one scale. Not sent: keep the draft's. Empty: nothing.
    statements: list[Annotated[UnicodeText, Field(max_length=300)]] | None = Field(
        default=None, max_length=20
    )
    statementAnswers: StatementAnswersIn = Field(default_factory=StatementAnswersIn)
    # They are asked after each picture StudyGaze shows, not after the session.
    perPicture: bool = False
    # What the researcher enters after each session. Not sent or empty: nothing.
    results: list[ResultIn] = Field(default_factory=list, max_length=20)
    # The areas of interest the eye tracker measures; with a question mark, whether
    # somebody looked at it. Not sent or empty: none.
    areas: list[Annotated[UnicodeText, Field(min_length=1, max_length=80)]] = Field(
        default_factory=list, max_length=20
    )
    # A study can ask its own statements and nothing else.
    measures: list[UnicodeText] = Field(max_length=_MEASURES)
    # Not sent: keep the draft's. Empty: none is stated.
    ethicsRef: UnicodeText | None = Field(default=None, max_length=200)
    # Where the study runs, one entry for each place.
    places: list[Annotated[UnicodeText, Field(max_length=80)]] | None = Field(
        default=None, max_length=12
    )
    conditionsDiffer: UnicodeText | None = Field(default=None, max_length=2000)
    # The compilation the form was opened on (None: there was no draft yet).
    # Sent by current clients; a save over a newer draft is refused.
    baseCompilationId: str | None = Field(default=None, max_length=64)


class MeasureSuggestionIn(BaseModel):
    model_config = {"extra": "forbid"}
    text: UnicodeText = Field(min_length=1, max_length=1000)
    design: Literal["within-subjects", "between-subjects"]
    topK: int = Field(default=3, ge=1, le=5)
    requestId: str | None = Field(default=None, max_length=128)


class MintTokensIn(BaseModel):
    """Request a batch of participant or session enrollment tokens."""

    count: int = 1
    grain: str = "participant"
    pilot: bool = False
    # The group these participants belong to, where the study compares existing ones.
    condition: UnicodeText | None = Field(default=None, max_length=200)
    # A link whose participant dropped out: it is revoked, and the one new
    # participant gets its place in the balanced order.
    replaces: str | None = None


class RedeemIn(BaseModel):
    """The token half of a participant connection string."""

    token: str


class ToggleIn(BaseModel):
    """One researcher-approved capture setting change."""

    instrument: str
    path: list[str]
    value: object
    rationale: str = ""


__all__ = [
    "ApproveIn",
    "ConversationTurnIn",
    "EventBatch",
    "FromGraphIn",
    "MintTokensIn",
    "MoveDecisionIn",
    "PaperIngestIn",
    "PaperLinksIn",
    "QuickProtocolIn",
    "RecipeRunIn",
    "RedeemIn",
    "StudyEventIn",
    "ToggleIn",
]
