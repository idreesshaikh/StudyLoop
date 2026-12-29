"""A preregistration draft: the registry's questions, answered from the protocol.

Headings, their order and which ones the registry requires follow the OSF
Preregistration, schema version 4:
https://api.osf.io/v2/schemas/registrations/697b72f611a8e98484c6139b/schema_blocks/
The short section follows AsPredicted, as OSF copies it:
https://api.osf.io/v2/schemas/registrations/64bab305769023000d0acdc0/schema_blocks/

What the protocol does not hold is marked as missing, never filled in.
"""

from __future__ import annotations

import math

from protocol.assignment import answer_text, arms, main_answer, sessions_per_participant
from protocol.capture import recorder_name
from protocol.conduct import count, table
from protocol.design_card import (
    TIME_FIELD,
    analysis_markdown,
    conditions_markdown,
    deviation_text,
    ethics_text,
    is_example,
    measure_name,
    measures_markdown,
    papers_markdown,
    participants_markdown,
    questions_markdown,
    recorders_markdown,
    relations_shared,
    sample_size_text,
    scoring_text,
    sentence,
    surveys_markdown,
    tasks_markdown,
)
from protocol.measures import AREAS, RELATIONS, relates
from protocol.questionnaires import questions_of

MISSING = "**Not recorded. Answer this before you register.**"


def gap(what: str) -> str:
    """One part of an answer that the protocol does not hold."""
    return f"{what}: {MISSING}"


#: The areas of a study that measures which parts of its web pages people look at.
PAGE_PARTS = {
    "Area of interest design": "Every heading, paragraph, list item, table row, code "
    "block and picture of the study's web pages is an area. The browser says where "
    "each one is while the page is scrolled, so nobody draws them.",
    "Size of AOIs": "As large as the part is on the screen. An eye tracker's error is "
    "about as large as a short paragraph, so each time comes with two more: one "
    "counts only the fixations further inside the part than the error, the other also "
    "those outside it but within the error.",
    "Distance between and placement of AOIs": "Where the page has them. The two other "
    "times show how much neighbouring parts could share.",
}


#: Where the researcher draws the areas.
DRAWN = {
    "Area of interest design": "Rectangles that the researcher draws on the pictures "
    "or on a session's video: {names}. A fixation counts for an area when its centre "
    "lies in it.\n\n"
    + gap("What each area holds, and that it is drawn before anyone sees the gaze"),
    "Size of AOIs": "The analysis reports each area's size in degrees and, beside the "
    "time on it, two more times: one counts only the fixations further inside than the "
    "measured error, the other also those outside but within it.\n\n"
    + gap("How much larger than its content each area is drawn"),
}


def ended(text: str) -> str:
    """A sentence's end. A measure can be a question, which has its own."""
    return text if text.endswith("?") else f"{text}."


def choice(*options: str) -> str:
    """A choice OSF leaves to the researcher."""
    names = "\n".join(f"- {name}" for name in options)
    return f"OSF's options:\n\n{names}\n\n{gap('The option that fits')}"


#: How StudyGaze records and processes gaze, for OSF's form about eye tracking: the
#: settings in StudyTrace's config.toml, calibration.py and fixations.py.
EYE_TRACKING = [
    ("Stimuli description", True, gap("What is on the screen, and how large it is")),
    ("Inter-trial interval", True, MISSING),
    (
        "Eye tracker type",
        True,
        "A stationary Tobii eye tracker, run by StudyGaze.\n\n"
        + gap("Its model and sampling frequency"),
    ),
    (
        "Display screen size",
        True,
        "StudyGaze saves the size and resolution of the screen with every session."
        "\n\n" + gap("The size and resolution"),
    ),
    ("Head movement restrictions", True, MISSING),
    ("Lighting conditions", True, MISSING),
    ("Immediate surroundings", True, MISSING),
    (
        "Calibration points",
        True,
        "Nine points, at 10%, 50% and 90% of the width and height of the screen. Nine "
        "others then measure the error. Unless you change its limits, StudyGaze asks "
        "for a new calibration when an eye is off by more than 1° on average or more "
        "than 20% of its samples are lost, in at most three attempts.\n\n"
        + gap("What happens when somebody can't be calibrated"),
    ),
    ("Area of interest design", True, MISSING),
    ("Size of AOIs", True, MISSING),
    ("Distance between and placement of AOIs", True, MISSING),
    (
        "Eye tracking processing algorithm",
        True,
        "I2MC (Hessels et al., 2017, https://doi.org/10.3758/s13428-016-0822-1), with "
        "its authors' settings for the tracker's sampling frequency.",
    ),
    (
        "Minimal fixation duration",
        True,
        "40 ms, after fixations closer than 0.7° and 30 ms are merged.",
    ),
    (
        "Upper velocity threshold",
        True,
        "None. I2MC doesn't use one: it clusters the gaze in windows of 200 ms.",
    ),
    (
        "Gap fill-in functions or noise reduction algorithms",
        True,
        "Gaps of up to 100 ms are interpolated (Steffen interpolation). From 120 Hz "
        "on, I2MC filters the copies of the gaze that it clusters at lower rates "
        "(Chebyshev filter). Nothing else is smoothed.",
    ),
    (
        "Eye(s) analyzed",
        True,
        "Both. I2MC clusters the gaze of each eye and averages the result. A "
        "fixation's position is the mean of the eyes that were found.",
    ),
    (
        "Pupil dilation processing",
        False,
        "None. The size of both pupils is saved as recorded and not analysed.",
    ),
    (
        "Validations of eye tracking data collection and processing",
        False,
        "Every session keeps its accuracy, precision and lost samples for each eye, "
        "measured after the calibration and again whenever the accuracy is checked.",
    ),
]


def _text(lines: list[str]) -> str:
    return "\n".join(lines).strip()


def _sentences(*parts: str) -> str:
    return " ".join(p for p in parts if p)


def _paragraphs(*parts: str | None) -> str:
    return "\n\n".join(p for p in parts if p)


class _Draft:
    """The answers to both forms, drawn from one design card."""

    def __init__(self, card: dict):
        self.card = card
        self.conduct = card["conduct"]
        self.conditions = card["conditions"] or []
        self.within = (card["participants"] or {}).get("design") == "within-subjects"
        self.compares = len(self.conditions) > 1
        self.relates = relates(card)
        self.groups = bool((card["participants"] or {}).get("groups"))
        #: With two factors, each person has one level of the second.
        self.split = bool((card["participants"] or {}).get("secondFactor"))
        self.planned = card["plannedAnalysis"] or []
        self.tests = [r for r in self.planned if "(two-sided)" in r["test"]]
        self.fields = {f for m in card["measures"] for f in m["fields"]}
        self.gaze = recorder_name("gaze") in card["recorders"]
        each = max((len(group) for group in arms(card).values()), default=1)
        #: Whether anybody has several sessions in one condition.
        self.repeats = bool(card["curated"]) or sessions_per_participant(card) > each

    def questions(self) -> str:
        return _text(questions_markdown(self.card)) + (
            "\n\nThe protocol holds questions, not hypotheses. If you expect a "
            "direction, add it here."
        )

    def data_so_far(self) -> str:
        """What StudyLoop can count. It cannot know what anyone has looked at."""
        if self.conduct["syntheticExample"]:
            return "StudyLoop holds only synthetic sessions for this example."
        counts = self.conduct["counts"]
        text = (
            f"StudyLoop holds {count(counts['study'], 'session')} and "
            f"{count(counts['pilot'], 'pilot session')} for this study. It cannot tell "
            "whether you have other data."
        )
        if counts["study"]:
            text += (
                " Data collection has started, so a registration made now does not "
                "come before the data."
            )
        return text

    def study_type(self) -> str:
        fits = choice(
            "Non-randomized study",
            "Quasi-experimental design",
            "Adjustment or control-based design",
            "Descriptive study",
            "Other",
        )
        if self.relates:
            return (
                "Observational Study. Nothing is assigned: everyone works the same "
                "way, and what they differ in is related to the main measure."
            )
        if not self.compares or self.card["curated"]:
            return f"{self.card['allocation']} {fits}"
        if self.split and self.groups:
            return (
                "An experiment in which every participant works under two conditions, "
                "compared between groups people belong to already. Neither the order "
                "nor the group is assigned at random, which OSF's option Randomized "
                f"Experiment asks for. {fits}"
            )
        if self.split:
            return (
                "Randomized Experiment. Each participant is assigned one group, "
                f"{' or '.join(self.card['factors'][1])}."
            )
        if self.within:
            return (
                "An experiment in which every participant works under every condition. "
                "The order is not assigned at random, which OSF's option Randomized "
                f"Experiment asks for. {fits}"
            )
        if self.groups:
            return (
                "A comparison of groups people belong to already. Nobody is assigned "
                "at random, which OSF's option Randomized Experiment asks for. "
                f"{fits}"
            )
        return "Randomized Experiment. Each participant is assigned one condition."

    def blinding(self) -> str:
        if not self.compares:
            return "No blinding is involved in this study. There is one condition."
        access = (self.card["aiAccess"] or {}).get("conditions") or {}
        by_ai = (
            self.card["controlConditions"]
            or len({rule["aiAllowed"] for rule in access.values()}) > 1
        )
        facts = _sentences(
            "The conditions differ in AI access, so participants have to be told what "
            "they may use."
            if by_ai
            else "",
            "The researcher sees each participant's condition.",
        )
        return f"{facts}\n\n{gap('Who is blind to the condition')}"

    def design(self) -> str:
        return _text(
            [
                *participants_markdown(self.card)[:1],
                *(
                    [f"- Conditions: {', '.join(self.conditions)}"]
                    if self.compares
                    else []
                ),
                "",
                *tasks_markdown(self.card),
            ]
        )

    def collection(self) -> str:
        people = self.card["participants"] or {}
        who, places = people.get("description"), people.get("places")
        recorders = sorted(
            {m["instrument"] for m in self.card["measures"] if m["instrument"]}
        )
        parts = [f"Participants: {sentence(who)}" if who else gap("Who takes part")]
        if places:
            parts[0] += f" The study runs in {' and '.join(places)}."
        if self.card["curated"]:
            parts.append("The sessions come from an existing dataset.")
        elif recorders:
            parts.append(
                (
                    "Each participant gets a link, which connects their editor to the "
                    "study."
                    if self.card["givesLinks"]
                    else "Sessions are recorded with StudyGaze on a Mac."
                )
                + " The table under Measured variables says what records each measure."
            )
        parts.append(
            gap("How people are recruited, who is eligible and what they are paid")
        )
        return "\n\n".join(parts)

    def sample_size(self) -> str:
        planned = (self.card["participants"] or {}).get("planned")
        if not planned:
            return MISSING
        text = f"{count(planned, 'participant')}."
        if self.compares:
            text += (
                f" About {round(planned / 2)} in each group, "
                f"{' and '.join(self.card['factors'][1])}."
                if self.split
                else " Each one works under every condition."
                if self.within
                else f" About {round(planned / len(self.conditions))} per condition."
                + (
                    ""
                    if self.groups or not self.card["givesLinks"]
                    else " The random draw keeps the groups close in size but not "
                    "always equal."
                )
            )
        return text

    def rationale(self) -> str:
        text = sample_size_text(self.card)
        why = (
            "Why a weaker relation would not matter"
            if self.card["relations"]
            else "Why you chose this effect size"
        )
        return f"{text}\n\n{gap(why)}" if text else MISSING

    def manipulated(self) -> str:
        if not self.compares:
            return "None. There is one condition."
        lines = _text(conditions_markdown(self.card))
        written = self.card["conditionsDiffer"]
        differ = written or gap("What differs between the conditions")
        if (self.card["aiAccess"] or {}).get("conditions"):
            return _paragraphs(lines, written)
        if self.split:
            first, second = (" or ".join(levels) for levels in self.card["factors"])
            how = (
                "is not manipulated: participants belong to these groups already."
                if self.groups
                else "is drawn for each participant."
            )
            return (
                f"- {first}: every participant works with both.\n"
                f"- {second} {how}\n\n{differ}"
            )
        if self.groups:
            none = "None. The conditions are groups participants belong to already."
            return _paragraphs(none, written)
        if factors := self.card["factors"]:
            return _text(
                [
                    *(f"- {' or '.join(levels)}" for levels in factors),
                    "",
                    "Every combination of the two is a condition.",
                    "",
                    differ,
                ]
            )
        if self.card["controlConditions"]:
            rules = "Which AI tools each condition may use, and how that is checked"
            return _paragraphs(lines, written, gap(rules))
        return f"{lines}\n\n{differ}"

    def measured(self) -> str:
        if not self.card["measures"]:
            return MISSING
        covariate = self.card["covariate"]
        return _text(
            [
                *measures_markdown(self.card),
                *(
                    [f"Pre-task covariate: `{covariate['field']}`.", ""]
                    if covariate
                    else []
                ),
                *surveys_markdown(self.card),
                *recorders_markdown(self.card),
            ]
        )

    def indices(self) -> str:
        lines = [
            f"- {s.get('title') or s['id']}: {scoring_text(s)}"
            for s in self.card["instruments"]
        ] or ["The protocol defines no combined scores."]
        if self.repeats:
            lines += [
                "",
                "When someone has several times or survey scores in one condition, the "
                "built-in tests use their mean.",
            ]
        return _text(lines)

    def models(self) -> str:
        if not self.card["analysisPlan"]:
            return MISSING
        text = _text([*analysis_markdown(self.card), deviation_text(self.card)])
        if self.compares and not self.tests:
            text += f"\n\n{gap('The test you will run yourself')}"
        return text

    def transformations(self) -> str:
        if not self.card["analysisPlan"]:
            return MISSING
        logged = [
            measure_name(m)
            for m in self.card["measures"]
            if m.get("analysisScale") == "log"
        ]
        if logged:
            return f"Log transformation: {', '.join(logged)}. Nothing else."
        return "None. The planned analyses use the values as recorded."

    def main_measure(self) -> str:
        """The name of the measure the conclusion rests on; empty when none is named."""
        ident = self.card["mainMeasure"]
        measures = self.card["measures"]
        return next((measure_name(m) for m in measures if m.get("id") == ident), "")

    def inference(self) -> str:
        alphas = {
            f"{p['inputs']['alpha']:g}"
            for p in self.card["samplePlans"]
            if not p.get("stale")
        }
        parts = []
        if self.tests:
            parts.append(
                "The planned tests are two-sided. "
                + (
                    f"Two factors give three answers. The conclusion rests on one, "
                    f"{answer_text(self.card, main_answer(self.card))}, which is "
                    "tested at the full alpha. The other two are secondary and "
                    "corrected with Holm's method, separately for each outcome."
                    if main_answer(self.card)
                    else "The three answers about the two factors are corrected with "
                    "Holm's method, separately for each outcome."
                    if self.card["factors"]
                    else "The comparisons of the conditions in pairs are corrected "
                    "with Holm's method, separately for each outcome."
                    if any(row["correction"] != "None" for row in self.tests)
                    else "They are not corrected for multiple comparisons."
                )
            )
        if main := self.main_measure():
            parts.append(
                f"Each other measure is related to the main measure ({main}). The "
                "p-values of these relations are corrected with Holm's method."
                if self.relates
                else f"The conclusion rests on the main measure ({main}). The others "
                "are secondary: their results are reported and don't change it."
            )
        if self.card["relations"]:
            parts.append(
                f"The sample size assumes alpha = 0.05{relations_shared(self.card)}."
            )
        elif alphas:
            pairs = math.comb(len(self.card["conditions"]), 2)
            tests = (
                max(
                    (
                        p["inputs"].get("answers", 3)
                        for p in self.card["samplePlans"]
                        if not p.get("stale")
                    ),
                    default=3,
                )
                if self.card["factors"]
                else pairs
            )
            shared = f", shared by {tests} comparisons" if tests > 1 else ""
            parts.append(
                f"The sample size assumes alpha = {' and '.join(sorted(alphas))}"
                f"{shared}."
            )
        else:
            parts.append(gap("The cut-off for a conclusion, such as alpha"))
        if not main and sum(len(r["outcomes"]) for r in self.tests) > 1:
            parts.append(gap("Which outcome is the main one"))
        if self.card["factors"] and self.tests and not self.card["mainAnswer"]:
            parts.append(gap("Which of the three answers the conclusion rests on"))
        return "\n\n".join(parts)

    def exclusions(self) -> str:
        checked = [
            s.get("title") or s["id"]
            for s in self.card["instruments"]
            if any(q.get("attention") for q in questions_of(s["items"]))
        ]
        counted = (
            f" The data say how many attention checks each participant missed in "
            f"{' and '.join(checked)}; nobody is excluded for it automatically."
            if checked
            else ""
        )
        return (
            "Sessions you mark as pilots or exclude are left out of the analysis. Each "
            f"decision keeps its reason and date.{counted}\n\n"
            + gap("The rules for excluding sessions or people, and for outliers")
        )

    def missing_data(self) -> str:
        if not self.card["analysisPlan"]:
            return MISSING
        parts = ["Missing values are not filled in; each test uses what was recorded."]
        if self.within and self.compares:
            parts.append(
                "Paired tests use only people with a value in each condition compared."
            )
        rules = {
            rule
            for survey in self.card["instruments"]
            for rule in (
                [scale.get("rule", "mean") for scale in survey.get("scales") or []]
                or [survey.get("scoring")]
            )
        }
        if rules & {"mean", "sum", "sus"}:
            parts.append("A score that misses an answer is not computed.")
        if "right" in rules:
            parts.append(
                "Where right answers are counted, a question without an answer counts "
                "as not right."
            )
        if TIME_FIELD in self.fields:
            parts.append(
                "A session whose tests never pass has no time to first passing test, "
                "so it is not in that comparison. The report counts these sessions per "
                "condition. Leaving them out can bias the comparison if one condition "
                "has more of them."
            )
        return " ".join(parts)

    def context(self) -> str:
        p, study = self.card["provenance"], self.card["study"] or {}
        return _text(
            [
                f"- Ethics reference: {ethics_text(study)}",
                f"- Protocol SHA-256: `{p['protocolHash']}`. Attach the replication "
                "kit: it holds the protocol, and its README says how to check this.",
                *(
                    ["", "Papers behind the design:", "", *papers_markdown(self.card)]
                    if self.card["literature"]
                    else []
                ),
            ]
        )

    def osf(self) -> list[tuple[str, list[tuple[str, bool, str]]]]:
        """OSF's pages, each with (question, required by OSF, answer)."""
        return [
            (
                "Overview",
                [
                    ("Research questions or hypotheses", True, self.questions()),
                    (
                        "Foreknowledge of data or evidence",
                        True,
                        f"{self.data_so_far()} "
                        + choice(
                            "Data does not yet exist",
                            "Data exists but the authors cannot observe it yet",
                            "Data exists but the authors have not observed it yet",
                            "Only people other than the authors have observed the data",
                            "Authors' limited observation of the data could not "
                            "influence their analysis decisions",
                            "Authors have observed the data, but have not performed "
                            "the proposed analyses",
                            "Authors have observed the data",
                            "Analyses in this plan have been conducted already",
                        ),
                    ),
                    (
                        "Explanation of foreknowledge and managing unintended "
                        "influences",
                        False,
                        MISSING,
                    ),
                ],
            ),
            (
                "Research Design",
                [
                    ("Study type", True, self.study_type()),
                    (
                        "Intention for causal interpretation",
                        False,
                        choice(
                            "No causal relationship inferred",
                            "Indirect inference on causal relationship(s)",
                            "Direct inference on causal relationship(s)",
                        ),
                    ),
                    ("Blinding of experimental treatments", True, self.blinding()),
                    (
                        "Additional blinding during research or analysis",
                        False,
                        MISSING,
                    ),
                    ("Study design", True, self.design()),
                    ("Randomization", False, self.card["allocation"]),
                ],
            ),
            (
                "Sampling",
                [
                    ("Data collection procedures", True, self.collection()),
                    ("Sample size", True, self.sample_size()),
                    ("Sample size rationale", False, self.rationale()),
                    ("Starting and stopping rules", True, MISSING),
                ],
            ),
            (
                "Variables",
                [
                    ("Manipulated variables", True, self.manipulated()),
                    ("Measured variables", True, self.measured()),
                    ("Indices", True, self.indices()),
                ],
            ),
            (
                "Analysis Plan",
                [
                    ("Statistical models", True, self.models()),
                    ("Transformations", True, self.transformations()),
                    ("Inference criteria", True, self.inference()),
                    ("Data inclusion and exclusion", True, self.exclusions()),
                    ("Missing data", True, self.missing_data()),
                    ("Other planned analysis", False, MISSING),
                ],
            ),
            *([("Eye tracking", self.eye_tracking())] if self.gaze else []),
            (
                "Other",
                [("Context and additional information", False, self.context())],
            ),
        ]

    def eye_tracking(self) -> list[tuple[str, bool, str]]:
        """OSF's questions about eye tracking, with what StudyGaze does for all."""
        pages = {"session.pagePartsLookedAtPct", "session.pageMinutes"} & self.fields
        found = dict(PAGE_PARTS) if pages else {}
        if names := [
            f"“{item['text'].rstrip(' ?？؟')}”"
            for survey in self.card["instruments"]
            if survey["id"] == AREAS
            for item in survey["items"]
        ]:
            for title, answer in DRAWN.items():
                told = answer.format(names=", ".join(names))
                found[title] = "\n\n".join(filter(None, [found.get(title), told]))
        return [
            (title, asked, found.get(title, answer))
            for title, asked, answer in EYE_TRACKING
        ]

    def dependent(self) -> str:
        """What the study explains. Where measures are related, that is the main one."""
        measures = [measure_name(m) for m in self.card["measures"]]
        main = self.main_measure()
        if not measures:
            return MISSING
        if self.relates and main:
            others = ", ".join(name for name in measures if name != main)
            return f"{ended(main)} What it is related to: {ended(others)}"
        key = (
            f" The key one is {ended(main)}"
            if main
            else " Name the key one."
            if len(measures) > 1
            else ""
        )
        return ended(", ".join(measures)) + key

    def analyses(self) -> str:
        rows = [r for r in self.planned if r["recipe"] == RELATIONS] or self.planned
        return (
            " ".join(
                f"{r['rq']}, {', '.join(r['outcomes'])}: {r['test']}." for r in rows
            )
            or MISSING
        )

    def as_predicted(self) -> list[tuple[str, str]]:
        study = self.card["study"] or {}
        return [
            ("Data collection", self.data_so_far()),
            (
                "Hypothesis",
                " ".join(q.get("text", "") for q in self.card["researchQuestions"]),
            ),
            ("Dependent variable", self.dependent()),
            (
                "Conditions",
                f"{len(self.conditions)}: {', '.join(self.conditions)}."
                if self.compares
                else "None. Everyone works the same way.",
            ),
            ("Analyses", self.analyses()),
            ("Outliers and Exclusions", MISSING),
            ("Sample Size", self.sample_size()),
            ("Other", MISSING),
            ("Name", study.get("title") or MISSING),
            (
                "Type of Project",
                "Experiment"
                if self.compares and (self.split or not self.groups)
                else MISSING,
            ),
        ]


def preregistration_markdown(card: dict) -> str:
    """The draft for a study's design card; the card needs its ``conduct``."""
    draft = _Draft(card)
    pages = draft.osf()
    answers = [(required, text) for _, page in pages for _, required, text in page]
    open_ = [required for required, text in answers if MISSING in text]
    form = "the OSF Preregistration (version 4), in its order"
    if draft.gaze:
        form += (
            ", and under Eye tracking those that OSF's form Eye-Tracking Research "
            "Methods (version 1) adds: use that form, or leave the page out"
        )
    lines = [
        f"# Preregistration draft: {(card['study'] or {}).get('title', '')}",
        "",
        f"**{len(open_)} of {len(answers)} answers need something from you.** OSF "
        f"requires {sum(open_)} of them.",
        "",
        f"This is a draft, not a registration. The questions are those of {form}. The "
        f"answers come from the applied protocol. Look for "
        f"“{MISSING.strip('*')}”, complete the answers, check the "
        "rest, then register it yourself at https://osf.io/registries.",
        "",
    ]
    if is_example(card):
        lines[2:2] = [
            "> **Example only. Do not register this.** It is made from StudyLoop's "
            "synthetic example study. Nobody took part and no such study is planned.",
            "",
        ]
    for page, questions in pages:
        lines += [f"## {page}", ""]
        for title, required, text in questions:
            optional = "" if required else " (optional)"
            lines += [f"### {title}{optional}", "", text, ""]
    lines += [
        "## Short version for AsPredicted",
        "",
        "AsPredicted asks fewer questions. These answers repeat the ones above.",
        "",
        *table(["Question", "Answer"], [list(row) for row in draft.as_predicted()]),
    ]
    return "\n".join(lines)
