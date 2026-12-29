"""The design card, the preregistration draft and the counts behind them."""

import copy
import json
import re

import pytest
import yaml
from protocol.conduct import (
    ai_use_markdown,
    flow_markdown,
    protocol_files,
    study_conduct,
    versions_markdown,
)
from protocol.design_card import (
    allocation_text,
    design_card,
    design_card_markdown,
    sample_size_text,
)
from protocol.measures import own_areas
from protocol.preregistration import MISSING, preregistration_markdown
from protocol.versioning import RECOMPUTE_HASH, content_hash

# OSF Preregistration, schema version 4, read 2026-12-24 from
# https://api.osf.io/v2/schemas/registrations/697b72f611a8e98484c6139b/schema_blocks/
OSF_V4 = """\
# Overview
Research questions or hypotheses *
Foreknowledge of data or evidence *
Explanation of foreknowledge and managing unintended influences
# Research Design
Study type *
Intention for causal interpretation
Blinding of experimental treatments *
Additional blinding during research or analysis
Study design *
Randomization
# Sampling
Data collection procedures *
Sample size *
Sample size rationale
Starting and stopping rules *
# Variables
Manipulated variables *
Measured variables *
Indices *
# Analysis Plan
Statistical models *
Transformations *
Inference criteria *
Data inclusion and exclusion *
Missing data *
Other planned analysis
# Other
Context and additional information
""".splitlines()

PROTOCOL = {
    "protocolVersion": 6,
    "study": {"id": "s", "title": "AI | speed", "researchers": ["R"], "ethicsRef": ""},
    "researchQuestions": [{"id": "RQ-1", "text": "Does AI change time?"}],
    "conditions": ["without AI", "with AI"],
    "controlConditions": ["without AI"],
    "participants": {
        "planned": 20,
        "design": "between-subjects",
        "counterbalanced": True,
        "description": "Professional developers",
    },
    "session": {"durationMinutes": 45, "taskDescription": "Fix a bug"},
    "measures": [
        {
            "id": "m",
            "construct": "time to first green",
            "instrument": "taskHarness",
            "fields": ["task_outcome.firstGreenMs"],
            "analysisRecipe": "mean-comparison",
        }
    ],
    "analysisPlan": [{"rq": "RQ-1", "recipes": ["mean-comparison"]}],
}
ANALYSIS = [
    {
        "rq": "RQ-1",
        "recipe": "mean-comparison",
        "outcomes": ["Time to first passing test"],
        "test": "Pooled-variance two-sample t-test (two-sided)",
        "effect": "Mean difference",
        "interval": "95%, from the same test",
        "correction": "None",
    }
]
PLAN = {
    "inputs": {
        "design": "between-subjects",
        "test": "two-sample-t",
        "distribution": "normal",
        "effect": 6.0,
        "sd": 10.0,
        "alpha": 0.05,
        "target_power": 0.8,
        "dropout": 0.1,
        "max_n": 400,
    },
    "required": {"recruitTotal": 98},
    "outcomeUnit": "minutes",
    "basis": "assumptions",
    "curve": [{"totalN": 4, "power": 0.123456}],
    "stale": False,
}
OLD, NEW = "a" * 64, "b" * 64


def link(condition="without AI", connected=True, revoked=False, expired=False):
    return {
        "conditions": [condition],
        "connected": connected,
        "revoked": revoked,
        "expired": expired,
    }


def session(sid, condition="without AI", **changes):
    return {
        "sessionId": sid,
        "participantId": sid,
        "condition": condition,
        "startedAt": "2026-12-24T09:00:00.000+00:00",
        "finished": True,
        "recorded": True,
        "pilot": False,
        "inclusionDecision": "undecided",
        "protocolHash": OLD,
        **changes,
    }


def conduct(sessions=(), links=(), **kwargs):
    kwargs = {"protocol_hash": NEW, "applied_at": "2026-12-23T09:00:00.000", **kwargs}
    return study_conduct(
        PROTOCOL["conditions"], list(links), list(sessions), {}, **kwargs
    )


def card(protocol=PROTOCOL, **kwargs):
    kwargs = {"analysis": ANALYSIS, "conduct": conduct(), **kwargs}
    return design_card(protocol, **kwargs)


def section(text: str, title: str) -> str:
    return re.split(r"\n#{2,3} ", text.split(f"# {title}\n", 1)[1], maxsplit=1)[0]


def test_flow_accounts_for_every_link_and_session():
    flow = conduct(
        [
            session("1"),
            session("2", finished=False),
            session("3", pilot=True, inclusionDecision="exclude"),
            session("4", inclusionDecision="exclude"),
            session("5", recorded=False, finished=False),
            session("7", "with AI"),
        ],
        [
            *[link()] * 5,
            link(connected=False),
            link(connected=False, revoked=True),
            link(connected=False, expired=True),
        ],
    )["flow"]
    without, with_ai = flow
    assert (without["linksCreated"], without["linksConnected"]) == (8, 5)
    assert without["linksNotConnected"] == {"revoked": 1, "expired": 1, "not used": 1}
    assert (without["sessionsStarted"], without["sessionsFinished"]) == (5, 3)
    assert without["sessionsLeftOut"] == {
        "excluded by the researcher": 1,
        "nothing recorded": 1,
        "pilot": 1,
    }
    assert without["sessionsAnalysed"] == 2
    assert (with_ai["sessionsStarted"], with_ai["sessionsAnalysed"]) == (1, 1)


def test_a_study_recorded_only_with_studygaze_names_no_links():
    links = [link(), link(connected=False), link(connected=False, expired=True)]
    text = "\n".join(flow_markdown(conduct([session("1")], links, gives_links=False)))
    assert "| Condition | Participants | Sessions started |" in text
    empty = flow_markdown(conduct(gives_links=False))
    assert empty[0] == "No sessions recorded."
    instruments = {"surveys": [], "recorders": ["studygaze"]}
    protocol = {**PROTOCOL, "instruments": instruments}
    draft = preregistration_markdown(card(protocol))
    assert "Sessions are recorded with StudyGaze on a Mac." in draft
    assert "link" not in (text + "".join(empty)).lower()
    assert "connects their editor" not in draft
    assert "connects their editor" in preregistration_markdown(card())
    says = allocation_text(protocol)
    assert "StudyGaze assigns the conditions at random in blocks of 2" in says
    assert "random draw" not in draft and "random draw" in preregistration_markdown(
        card()
    )
    assert "drawn at random by the server" in allocation_text(PROTOCOL)


@pytest.mark.parametrize(
    ("applied_at", "current", "used", "expected"),
    [
        ("2026-12-23T09:00:00.000", OLD, OLD, "applied-before"),
        ("2026-12-23T09:00:00.000", NEW, OLD, "older-links"),
        ("2026-12-25T09:00:00.000", NEW, OLD, "changed"),
        ("2026-12-25T09:00:00.000", OLD, OLD, "applied-again"),
        ("2026-12-25T09:00:00.000", OLD, None, "unknown"),
        (None, OLD, OLD, "unknown"),
    ],
)
def test_a_protocol_changed_after_the_first_session_is_named(
    applied_at, current, used, expected
):
    record = conduct(
        [session("1", protocolHash=used)], applied_at=applied_at, protocol_hash=current
    )
    assert record["protocolChange"] == expected
    text = "\n".join(versions_markdown(record))
    assert ("changed after data collection started" in text) == (expected == "changed")
    assert ("ran under an earlier protocol" in text) == (expected == "older-links")


def test_ai_use_is_counted_in_every_condition_over_the_analysed_sessions():
    record = conduct(
        [
            session("1", "with AI", aiUse=True, models=["claude-opus-4-8", "gpt-5"]),
            session("2", "with AI", aiUse=True, models=["gpt-5"]),
            session("3", "with AI", aiUse=True, models=["left-out"], pilot=True),
            session("4", "with AI"),
            session("5"),
            session("6", aiUse=None),
        ]
    )
    rows = ai_use_markdown(record)
    assert "| without AI | 0 of 1 | None named |" in rows
    assert "| with AI | 2 of 3 | claude-opus-4-8 (1), gpt-5 (2) |" in rows
    assert "## AI use" in design_card_markdown(card(conduct=record))
    assert ai_use_markdown(conduct([]))[0].startswith("No session")
    unwatched = ai_use_markdown(conduct([session("1", aiUse=None)]))
    assert "| without AI | Not recorded | None named |" in unwatched


def test_the_card_leaves_out_what_a_study_does_not_have():
    """No AI rules and no recorded AI use, so the card says nothing about AI."""
    tasks = [
        {"id": f"t{n}", "title": f"Task {n}", "description": f"Book trip {n}."}
        for n in (1, 2)
    ]
    plain = {key: value for key, value in PROTOCOL.items() if key != "aiAccess"}
    plain = {
        **plain,
        "controlConditions": [],
        "tasks": tasks,
        "session": {"durationMinutes": 30, "taskDescription": "Book trip 1."},
        "study": {**PROTOCOL["study"], "ethicsRef": "pending: not yet obtained"},
        "instruments": {"recorders": ["screen", "gaze"]},
        "measures": [
            {
                "id": "E11",
                "construct": "fixation duration",
                "instrument": "gaze",
                "fields": ["session.fixationMedianMs"],
                "analysisRecipe": "gaze-by-condition",
            }
        ],
    }
    record = design_card(plain, conduct=conduct([session("1")]))
    text = design_card_markdown(record)
    assert "## Conditions\n" in text and "## AI use" not in text
    assert text.count("Book trip 1.") == 1
    assert "Also recorded: Screen." in text
    assert "Ethics reference: Not recorded" in text


def test_a_session_with_no_condition_still_shows_in_the_flow():
    rows = flow_markdown(conduct([session("1", "")]))
    assert any(row.startswith("| Not recorded | 0 | 0 | 1 |") for row in rows)


def test_pilot_sessions_do_not_start_data_collection():
    record = conduct([session("1", pilot=True)], applied_at="2026-12-25T09:00:00.000")
    assert record["protocolChange"] == "no-sessions"
    assert record["firstSessionAt"] is None
    assert record["counts"] == {"study": 0, "pilot": 1}


def test_versions_count_sessions_and_ship_their_text():
    record = study_conduct(
        ["a"],
        [],
        [session("1"), session("2", protocolHash=NEW), session("3")],
        {OLD: {"x": 1}, NEW: {"x": 2}, "c" * 64: {"x": 3}},
        protocol_hash=NEW,
        applied_at="2026-12-25T09:00:00.000",
    )
    text = versions_markdown(record)[0]
    assert "2 protocol versions: 2 under `aaaaaaaa`, 1 under `bbbbbbbb` (the" in text
    assert protocol_files(record) == {
        f"protocols/{OLD}.yaml": b"x: 1\n",
        f"protocols/{NEW}.yaml": b"x: 2\n",
    }


def test_the_published_recipe_gives_the_hash_every_export_uses(tmp_path, monkeypatch):
    protocol = {**PROTOCOL, "study": {**PROTOCOL["study"], "title": "Café – 測試"}}
    (tmp_path / "protocol.yaml").write_text(
        yaml.safe_dump(protocol, sort_keys=False), encoding="utf-8"
    )
    monkeypatch.chdir(tmp_path)
    printed = []
    code = RECOMPUTE_HASH.split("```python\n")[1].split("```")[0]
    exec(code, {"print": printed.append})  # noqa: S102
    assert printed == [content_hash(protocol)]


def test_the_card_reads_as_a_design_and_leaves_the_curve_in_json():
    record = card(plans=[PLAN])
    text = design_card_markdown(record)
    headings = re.findall(r"^## (.+)$", text, re.MULTILINE)
    assert headings == [
        "Research questions",
        "Conditions and AI access",
        "Participants and design",
        "Allocation",
        "Tasks and session",
        "Measures",
        "Planned analysis",
        "Sample size",
        "Papers behind the design",
        "Decisions on sessions",
        "Participant flow",
        "AI use",
        "Protocol versions",
        "Provenance",
    ]
    assert "Does AI change time?" in section(text, "Research questions")
    assert (
        "Recruit 98: at least 80% power to detect a difference of 6 minutes (standard "
        "deviation 10) with a two-sample t-test, two-sided alpha 0.05, 10% dropout."
    ) in text
    assert "Pooled-variance two-sample t-test" in section(text, "Planned analysis")
    shares = {"distribution": "binary", "share_a": 0.7, "share_b": 0.4}
    record["samplePlans"] = [
        {**PLAN, "inputs": {**PLAN["inputs"], **shares, "test": "fisher"}}
    ]
    first, second = record["conditions"]
    assert (
        f"to detect a difference between 70% ({first}) and 40% ({second}) with "
        "Fisher's exact test, two-sided alpha 0.05"
    ) in sample_size_text(record)
    record["samplePlans"] = [PLAN]
    assert "0.123456" not in text and "```" not in text
    assert "fixed in advance" not in text.lower()
    assert record["samplePlans"][0]["curve"] == PLAN["curve"]
    json.dumps(record)


def test_each_paper_is_a_reference_that_says_what_it_supports():
    protocol = copy.deepcopy(PROTOCOL)
    protocol["measures"] = [
        {
            "id": "tlx",
            "construct": "Workload",
            "instrument": "tlx",
            "fields": ["tlx.score"],
        }
    ]
    papers = [
        {
            "paperRef": "doi:10.1/x",
            "justifies": ["RQ-1", "tlx"],
            "title": "Does it help?",
            "authors": ["Ada One", "Bo Two"],
            "year": 2024,
            "venue": "ICSE",
        },
        {
            "paperRef": "pdf:abc",
            "justifies": ["RQ-1"],
            "title": "A report",
            "authors": [f"Author {n}" for n in range(7)],
        },
        # Cited by the protocol, not in the study's Literature.
        {"paperRef": "arxiv:2507.09089", "justifies": ["RQ-1"]},
    ]
    text = section(
        design_card_markdown(card(protocol, literature=papers)),
        "Papers behind the design",
    )
    assert text.strip().split("\n") == [
        "- Ada One, Bo Two (2024). Does it help? ICSE. https://doi.org/10.1/x. "
        "Supports RQ-1, Workload.",
        "- Author 0 et al. A report. Supports RQ-1.",
        "- https://arxiv.org/abs/2507.09089. Supports RQ-1.",
    ]
    assert "No paper is linked to the protocol." in design_card_markdown(card())


def test_the_sample_size_says_when_the_protocol_plans_another_number():
    planned = {"recruited": 20, "power": 0.23}
    text = design_card_markdown(card(plans=[{**PLAN, "plannedPower": planned}]))
    assert "The protocol planned 20, which gives 23% power." in text
    planned["recruited"] = 98
    text = design_card_markdown(card(plans=[{**PLAN, "plannedPower": planned}]))
    assert "The protocol planned" not in text


def test_ai_access_is_a_table_when_the_protocol_holds_it():
    protocol = copy.deepcopy(PROTOCOL)
    protocol["aiAccess"] = {
        "conditions": {
            "without AI": {
                "aiAllowed": False,
                "enforcement": ["locked-environment"],
                "verification": ["self-report"],
            },
            "with AI": {
                "aiAllowed": True,
                "allowedTools": ["Copilot"],
                "enforcement": ["none"],
                "verification": ["none"],
            },
        },
        "deviationStrategy": "per-protocol",
    }
    text = design_card_markdown(card(protocol))
    assert "| without AI | No | None | locked environment | self report |" in text
    assert "| with AI | Yes | Copilot | none | none |" in text
    assert "do not establish whether AI was used" in text
    assert "analyse only people who followed their condition" in text
    assert "by the condition they were planned in. Run the protocol's" in text


def test_allocation_describes_the_draw_and_the_rotation():
    drawn = allocation_text(PROTOCOL)
    assert "at random" in drawn and "2 more links in use" in drawn
    crossover = copy.deepcopy(PROTOCOL)
    crossover["participants"]["design"] = "within-subjects"
    rotated = allocation_text(crossover)
    assert "not randomised: it rotates by participant number" in rotated
    assert "P01: without AI, then with AI. P02: with AI, then without AI." in rotated
    crossover["participants"]["counterbalanced"] = False
    assert "The order is without AI, then with AI." in allocation_text(crossover)
    single = allocation_text({**PROTOCOL, "conditions": ["one"]})
    assert single == "There is one condition, so nothing is assigned."


def test_the_draft_asks_osf_s_questions_in_osf_s_order():
    text = preregistration_markdown(card(plans=[PLAN]))
    osf = text.split("## Short version for AsPredicted")[0]
    asked = [
        f"# {m[2]}" if m[1] == "##" else m[2]
        for m in re.finditer(r"^(###?) (.+)$", osf, re.MULTILINE)
    ]
    expected = [
        line if line.startswith("#") else line.removesuffix(" *") for line in OSF_V4
    ]
    assert [a.removesuffix(" (optional)") for a in asked] == expected
    assert [a for a in asked if a.endswith("(optional)")] == [
        f"{line} (optional)" for line in OSF_V4 if line[0] != "#" and line[-1] != "*"
    ]


def test_the_draft_counts_its_gaps_and_invents_no_answer():
    text = preregistration_markdown(card())
    osf = text.split("## Short version for AsPredicted")[0]
    answers = re.split(r"^### ", osf, flags=re.MULTILINE)[1:]
    gaps = sum(MISSING in a for a in answers)
    assert f"**{gaps} of 23 answers need something from you.**" in text
    for title in ("Starting and stopping rules", "Sample size rationale (optional)"):
        assert section(text, title).strip() == MISSING
    for title, words in {
        "Foreknowledge of data or evidence": "0 sessions and 0 pilot sessions",
        "Intention for causal interpretation (optional)": "- Direct inference",
        "Blinding of experimental treatments": "have to be told",
        "Inference criteria": "alpha",
        "Data inclusion and exclusion": "for outliers",
    }.items():
        assert words in section(text, title) and MISSING in section(text, title)
    # A saved plan answers the size, never why that effect was chosen.
    planned = preregistration_markdown(card(plans=[PLAN]))
    assert "alpha = 0.05" in section(planned, "Inference criteria")
    assert MISSING not in section(planned, "Inference criteria")
    assert MISSING in section(planned, "Sample size rationale (optional)")


def test_a_study_with_gaze_answers_osf_s_questions_about_eye_tracking():
    assert "Eye tracking" not in preregistration_markdown(card())
    text = preregistration_markdown(
        card({**PROTOCOL, "instruments": {"recorders": ["screen", "gaze"]}})
    )
    assert "Eye-Tracking Research Methods" in text and "of 41 answers" in text
    known = ("Eye tracking processing algorithm", "Minimal fixation duration")
    for title in known:
        assert MISSING not in section(text, title)
    for title in ("Lighting conditions", "Calibration points"):
        assert MISSING in section(text, title)


def test_two_factors_are_what_is_varied_and_share_the_significance_level():
    names = ["List + Small", "List + Large", "Grid + Small", "Grid + Large"]
    factors = [["List", "Grid"], ["Small", "Large"]]
    people = {**PROTOCOL["participants"], "design": "within-subjects"}
    protocol = {**PROTOCOL, "conditions": names, "factors": factors}
    protocol |= {"participants": people, "controlConditions": []}
    varied = {"conditions": 4, "factors": True}
    plan = {**PLAN, "inputs": {**PLAN["inputs"], **varied}}
    text = preregistration_markdown(card(protocol, plans=[plan]))
    assert "- List or Grid\n- Small or Large\n" in section(
        text, "Manipulated variables"
    )
    sample = section(text, "Sample size rationale (optional)")
    assert "alpha 0.05 shared by 3 comparisons" in sample and "one factor" in sample
    assert "Which of the three answers" in text
    named = card(
        {**protocol, "mainAnswer": "first"},
        plans=[{**plan, "inputs": {**plan["inputs"], "answers": 1}}],
    )
    text = preregistration_markdown(named)
    assert "Which of the three answers" not in text and "shared by" not in text
    assert "rests on one, List against Grid, which is tested at the full alpha" in text
    # Each person sees one size only, and the plan is for whether that matters.
    apart = {**people, "secondFactor": "between-subjects"}
    question = {"split": True, "interaction": True, "test": "wilcoxon"}
    plan["inputs"] |= {"design": "within-subjects", **question}
    split = card({**protocol, "participants": apart}, plans=[plan])
    sample = sample_size_text(split)
    assert "to detect a change of" in sample
    assert (
        "difference between List and Grid, from Small to Large, with a Mann" in sample
    )
    text = preregistration_markdown(split)
    assert "in each group" in section(text, "Sample size")
    assert "is in one group only: Small or Large" in text
    # Who is in which group is drawn or stated elsewhere: the orders don't claim it.
    assert not re.search(r"P01: [^.]*(Small|Large)", text)
    assert "Mixed, with two factors: List or Grid within subjects" in (
        design_card_markdown(split)
    )


def test_a_plan_for_shares_names_the_conditions_only_when_there_are_two():
    shares = {"distribution": "binary", "share_a": 0.4, "share_b": 0.7}
    for names, said in {
        ("a", "b"): "between 40% (a) and 70% (b)",
        ("a", "b", "c"): "between 40% and 70%",
    }.items():
        inputs = {**PLAN["inputs"], **shares, "conditions": len(names)}
        planned = card(
            {**PROTOCOL, "conditions": list(names)}, plans=[{**PLAN, "inputs": inputs}]
        )
        assert said in sample_size_text(planned)


def test_the_draft_says_which_measure_the_conclusion_rests_on():
    second = {**PROTOCOL["measures"][0], "id": "n", "construct": "usability"}
    second["fields"] = ["survey_response.score"]
    two = {**PROTOCOL, "measures": [*PROTOCOL["measures"], second]}
    text = preregistration_markdown(card(two))
    assert "Name the key one." in text and "main measure" not in text
    named = card({**two, "mainMeasure": "n"})
    text = preregistration_markdown(named)
    assert "The key one is Usability." in text and "Name the key one" not in text
    assert "The conclusion rests on the main measure (Usability)." in text
    assert "| Usability (main measure) |" in design_card_markdown(named)


def test_only_a_study_about_ai_is_asked_which_tools_a_condition_may_use():
    about_ai = section(preregistration_markdown(card()), "Manipulated variables")
    other = {**PROTOCOL, "controlConditions": [], "aiAccess": None}
    text = section(preregistration_markdown(card(other)), "Manipulated variables")
    assert "What differs between the conditions" in text
    assert "What differs between the conditions" not in about_ai


def test_what_differs_between_the_conditions_is_in_the_researchers_words():
    words = "The training is one hour online, in the week between the tests."
    levels = [["Before", "After"], ["Training", "Comparison"]]
    split = {
        "conditions": [f"{a} + {b}" for a in levels[0] for b in levels[1]],
        "factors": levels,
        "participants": {
            **PROTOCOL["participants"],
            "secondFactor": "between-subjects",
        },
    }
    for change in ({}, split, {"aiAccess": None, "controlConditions": []}):
        protocol = {**PROTOCOL, **change, "conditionsDiffer": words}
        text = section(
            preregistration_markdown(card(protocol)), "Manipulated variables"
        )
        assert words in text and "What differs between the conditions" not in text
        assert f"How they differ:\n\n{words}" in design_card_markdown(card(protocol))
    assert "How they differ" not in design_card_markdown(card())


def test_three_conditions_leave_the_test_and_a_whole_group_size_to_answer():
    protocol = {**PROTOCOL, "conditions": ["a", "b", "c"]}
    untested = [{**ANALYSIS[0], "test": "No test: two conditions only"}]
    text = preregistration_markdown(card(protocol, analysis=untested))
    assert "About 7 per condition" in section(text, "Sample size")
    assert MISSING in section(text, "Statistical models")
    assert MISSING not in section(
        preregistration_markdown(card()), "Statistical models"
    )


def test_the_draft_says_when_data_collection_has_started():
    text = preregistration_markdown(card(conduct=conduct([session("1")])))
    answer = section(text, "Foreknowledge of data or evidence")
    assert "1 session and 0 pilot sessions" in answer
    assert "does not come before the data" in answer


def test_the_synthetic_example_says_it_is_one():
    example = conduct([session("1")], synthetic_example=True)
    text = preregistration_markdown(card(conduct=example))
    assert "**Example only. Do not register this.**" in text[:200]
    assert "Nobody took part" in design_card_markdown(card(conduct=example))


def test_existing_groups_are_never_called_assigned():
    protocol = copy.deepcopy(PROTOCOL)
    protocol["conditions"] = ["Novices", "Experts"]
    protocol.pop("controlConditions")
    protocol["participants"]["groups"] = True
    assert "Nobody is assigned" in allocation_text(protocol)
    draft = preregistration_markdown(card(protocol, plans=[PLAN]))
    assert "groups people belong to already" in draft
    assert "assigned one condition" not in draft and "assigned condition" not in draft
    assert "drawn at random" not in draft and "random draw" not in draft
    assert "None. The conditions are groups participants belong to already." in draft


def test_relating_measures_is_registered_as_an_observation():
    protocol = copy.deepcopy(PROTOCOL)
    protocol["conditions"] = ["Everyone"]
    protocol.pop("controlConditions")
    protocol["participants"].pop("counterbalanced")
    protocol["measures"].append(
        {**protocol["measures"][0], "id": "trust", "construct": "Trust in AI"}
    )
    protocol["mainMeasure"] = protocol["measures"][0]["id"]
    protocol["analysisPlan"][0]["recipes"].append("correlation")
    relations = {"tested": 4, "weakest": 0.35, "needed": 125}
    text = design_card(protocol, conduct=conduct(), relations=relations)
    draft = preregistration_markdown(text)
    assert section(draft, "Study type").strip().startswith("Observational Study.")
    assert "Correlational, one condition" in section(draft, "Study design")
    assert "assigned" not in section(draft, "Study design")
    assert "No blinding" in section(draft, "Blinding of experimental treatments")
    assert (
        "20 participants find a relation of 0.35 or stronger (Spearman's rho) with 80% "
        "power at a two-sided alpha of 0.05, shared by 4 relations."
    ) in section(draft, "Sample size rationale (optional)")
    inference = section(draft, "Inference criteria")
    assert "corrected with Holm's method" in inference
    assert "alpha = 0.05, shared by 4 relations" in inference
    assert "Not recorded" not in inference
    assert "by the condition" not in section(draft, "Statistical models")
    predicted = draft.split("## Short version for AsPredicted")[1]
    assert (
        "| Dependent variable | Time to first passing test. What it is related to: "
        in predicted
    )
    assert "| Conditions | None. Everyone works the same way. |" in predicted
    assert "Conditions:" not in section(draft, "Study design")


def test_values_are_averaged_only_where_somebody_has_several():
    def said(tasks: int) -> bool:
        protocol = copy.deepcopy(PROTOCOL)
        protocol["tasks"] = [
            {"id": f"t{i}", "title": f"Task {i}"} for i in range(tasks)
        ]
        return "use their mean" in preregistration_markdown(card(protocol))

    each = 1 if PROTOCOL["participants"]["design"] == "between-subjects" else 2
    assert said(2 * each) and not said(each)


def test_the_order_of_tasks_is_said_where_nobody_changes_condition():
    people = {"design": "between-subjects", "planned": 12}
    study = {
        "protocolVersion": 7,
        "conditions": ["Everyone"],
        "tasks": [{"id": name, "title": name} for name in ("read", "build", "test")],
    }
    fixed = allocation_text({**study, "participants": people})
    assert fixed.endswith("Everyone gets the tasks in the same order.")
    balanced = allocation_text(
        {**study, "participants": {**people, "counterbalanced": True}}
    )
    assert balanced.endswith("Task order rotates by participant number.")
    some = allocation_text(
        {**study, "participants": {**people, "tasksPerCondition": 2}}
    )
    assert "Each participant does 2 of the tasks." in some


def test_a_measure_can_be_a_question_and_an_effect_one_minute():
    right = {**PROTOCOL["measures"][0], "id": "r", "construct": "Right hotel?"}
    right["fields"] = ["survey_response.responses.right"]
    protocol = {**PROTOCOL, "measures": [*PROTOCOL["measures"], right]}
    one = {**PLAN, "inputs": {**PLAN["inputs"], "effect": 1.0}}
    made = card({**protocol, "mainMeasure": "r"}, plans=[one])
    draft = preregistration_markdown(made)
    assert "Right hotel? The key one is Right hotel? |" in draft and "?." not in draft
    assert "a difference of 1 minute " in sample_size_text(made)
    assert "\n\n## Sample size\n" in design_card_markdown(made)


def test_page_parts_are_areas_nobody_draws():
    parts = {
        "id": "E15",
        "construct": "page parts looked at",
        "instrument": "gaze",
        "fields": ["session.pagePartsLookedAtPct"],
        "analysisRecipe": "gaze-by-condition",
    }
    gaze = {**PROTOCOL, "instruments": {"recorders": ["screen", "gaze", "browser"]}}
    title = "Area of interest design"
    drawn = preregistration_markdown(card(gaze))
    found = preregistration_markdown(card({**gaze, "measures": [parts]}))
    assert section(drawn, title).strip() == MISSING
    assert "nobody draws them" in section(found, title)


def test_the_areas_a_study_names_are_drawn_by_the_researcher():
    survey, measures = own_areas(["Price tag", "Warning sign?"])
    recorded = {"recorders": ["screen", "gaze"], "surveys": [survey]}
    made = card({**PROTOCOL, "measures": measures, "instruments": recorded})
    draft = preregistration_markdown(made)
    design = section(draft, "Area of interest design")
    assert "“Price tag”, “Warning sign”" in design and MISSING.strip("*") in design
    assert "size in degrees" in section(draft, "Size of AOIs")
    markdown = design_card_markdown(made)
    assert "| Share of gaze on Price tag | Eye tracking" in markdown
    assert "the percentage of the looking time spent on each" in markdown
