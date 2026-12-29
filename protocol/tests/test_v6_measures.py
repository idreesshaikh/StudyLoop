import copy
from pathlib import Path

import pytest
from protocol.capture import producer_capabilities
from protocol.derive import derive_overlay_settings
from protocol.design_card import outcome_name
from protocol.loader import load_protocol, validate_protocol
from protocol.measures import (
    answered,
    counted_answer,
    normalized_measures,
    own_areas,
    own_results,
    own_statements,
    shipped_instruments,
)
from protocol.questionnaires import score_survey, score_survey_scales
from protocol.versioning import (
    compare_designs,
    content_hash,
    provenance,
    version_record,
)

EXAMPLE = Path(__file__).parents[1] / "examples/planner-v6.yaml"


def test_own_statements_are_the_questionnaire_studygaze_makes_of_them():
    texts = [
        "I felt in control",
        "I felt in control!",
        "Ich fühlte mich überfordert",
        "我能集中注意力",
    ]
    survey, measure = own_statements(texts)
    assert [(i["id"], i["text"]) for i in survey["items"]] == [
        ("i_felt_in_control", texts[0]),
        ("i_felt_in_control_2", texts[1]),
        ("ich_fuhlte_mich_uberfordert", texts[2]),
        ("statement", texts[3]),
    ]
    assert len(measure["fields"]) == 4
    # Each one is an outcome of its own, called by its words.
    asked = {"instruments": {"surveys": [survey]}}
    assert outcome_name(measure, measure["fields"][1], asked) == f"“{texts[1]}”"
    alone = own_statements(texts[:1])[1]
    assert outcome_name(alone, alone["fields"][0], asked) == "Agreement with statements"
    # StudyGaze's tests/questionnaires.test.ts expects the same hashes.
    two, answered = own_statements(texts, points=2, low="Nein")
    assert answered["construct"] == "answers to own questions"
    assert [version_record(s)["sha256"] for s in (survey, two)] == [
        "3099dec23b26ea344202a8f17855d8c2f4dd6fa2a0182debfa4889823465cfc7",
        "97ec362187987077db0ea9a1191567b7559ccb1b45dcb609d61bbb14a2cb00d7",
    ]


def test_the_main_measure_is_one_of_the_measures():
    study = load_protocol(EXAMPLE)
    named = {**study, "mainMeasure": study["measures"][0]["id"]}
    assert validate_protocol(named) == validate_protocol(study) == []
    wrong = validate_protocol({**study, "mainMeasure": "E999"})
    assert wrong == ["mainMeasure: not one of the measures"]
    wrong = validate_protocol({**study, "mainAnswer": "first"})
    assert wrong == ["mainAnswer: the study has no two factors"]


def _given(survey, responses):
    """Whether these answers count for the questionnaire."""
    payload = {
        "instrumentId": survey["id"],
        "instrumentVersion": survey["version"],
        "instrumentHash": version_record(survey)["sha256"],
        "responses": responses,
    }
    return answered(survey, payload) is not None


def test_ratings_after_each_picture_count_with_their_mean():
    texts = ["I like it"]
    after, rated = own_statements(texts)[0], own_statements(texts, True)[0]
    assert rated == {**after, "timing": "each-picture"}
    # StudyGaze exports the mean over the pictures, which can lie between two points.
    assert [_given(s, {"i_like_it": 4.25}) for s in (after, rated)] == [False, True]
    assert not _given(rated, {"i_like_it": 7.5})


def test_the_researcher_enters_a_studys_own_results():
    survey, measures = own_results(
        [("Errors", 24), ("Found it", 1), ("Mean in ms", 5000)]
    )
    assert (survey["id"], survey["answeredBy"]) == ("results", "researcher")
    assert [item["scale"]["max"] for item in survey["items"]] == [24, 1, 5000]
    assert [m["construct"] for m in measures] == ["Errors", "Found it", "Mean in ms"]
    protocol = {
        **load_protocol(EXAMPLE),
        "protocolVersion": 7,
        "measures": measures,
        "analysisPlan": [{"rq": "RQ-P1", "recipes": ["typed-measures"]}],
    }
    protocol.pop("covariate", None)

    def problems(survey):
        protocol["instruments"] = {"recorders": ["screen"], "surveys": [survey]}
        return validate_protocol(protocol)

    assert problems(survey) == []
    # Whether it happened is counted; a number is compared like any other.
    assert [counted_answer(protocol, m) for m in measures] == [None, "Yes", None]
    # Each counts by itself, also when another isn't entered yet, and can be a half.
    # Those entered before a result was added to the study have another hash.
    given = {"errors": 7.5, "found_it": 0.5, "gone": 1}
    entry = {"instrumentId": "results", "instrumentHash": "older", "responses": given}
    assert answered(survey, entry) == {"errors": 7.5}
    assert answered(survey, {**entry, "responses": {"errors": 25}}) == {}
    assert answered(survey, {**entry, "instrumentId": "sus"}) is None
    # StudyGaze's tests/questionnaires.test.ts expects the same hash.
    entered = ["Errors", "Score (out of 20)", "Finished the task?"]
    here, _ = own_results([(n, 1 if n[-1] == "?" else 100_000) for n in entered])
    assert version_record(here)["sha256"] == (
        "84e7b72fbd4192b1382e1522164038bd144c696a7ee88cc342460fe7108089c2"
    )
    # StudyGaze has boxes for this one questionnaire only.
    assert problems({**survey, "scoring": "mean"}) != []

    # People answer on a scale they can overlook, so only a researcher has more steps.
    asked = {k: v for k, v in survey.items() if k != "answeredBy"}
    assert any("2–101" in problem for problem in problems(asked))


def test_the_gaze_answers_for_the_areas_a_study_names():
    survey, measures = own_areas(["Price tag", "Warning sign?", "Price tag?"])
    assert (survey["id"], survey["answeredBy"]) == ("areas", "gaze")
    assert [item["scale"]["max"] for item in survey["items"]] == [100, 1, 1]
    assert [(m["id"], m["construct"]) for m in measures] == [
        ("areas-price_tag", "Share of gaze on Price tag"),
        ("areas-warning_sign", "Warning sign looked at?"),
        ("areas-price_tag_2", "Price tag looked at?"),
    ]
    protocol = {
        **load_protocol(EXAMPLE),
        "protocolVersion": 7,
        "measures": measures,
        "analysisPlan": [{"rq": "RQ-P1", "recipes": ["typed-measures"]}],
    }
    protocol.pop("covariate", None)

    def problems(survey, *recorders):
        protocol["instruments"] = {"recorders": [*recorders], "surveys": [survey]}
        return validate_protocol(protocol)

    assert problems(survey, "screen", "gaze") == []
    assert any("need eye tracking" in found for found in problems(survey, "screen"))
    assert problems({**survey, "answeredBy": "researcher"}, "screen", "gaze") != []
    assert [counted_answer(protocol, m) for m in measures] == [None, "Yes", "Yes"]
    # An area that wasn't drawn in a session has no answer there, and the others count.
    entry = {"instrumentId": "areas", "responses": {"price_tag": 12.5}}
    assert answered(survey, entry) == {"price_tag": 12.5}


def test_a_results_name_can_state_its_highest_number():
    names = {
        "Questions answered correctly (out of 6)": 6,
        "Score /20": 20,
        "ECG score (0–20 points)": 20,
        "Quality, 0 to 10": 10,
        # Not a highest number, or not one that a number could be under.
        "Errors per 100 words": 100_000,
        "Mistakes/100 words": 100_000,
        "Accuracy (0 to 1)": 100_000,
        "Errors in task 0-3b": 100_000,
    }
    survey, _ = own_results([(name, 100_000) for name in names])
    highest = {item["text"]: item["scale"]["max"] for item in survey["items"]}
    assert highest == names
    survey, _ = own_results([("Score (out of 20)", 30), ("Any left?", 1)])
    assert [item["scale"]["max"] for item in survey["items"]] == [30, 1]


def test_pictures_are_only_rated_and_only_without_studycode():
    protocol = load_protocol(EXAMPLE)
    survey = own_statements(["I like it"], True)[0]

    def problems(instruments):
        doc = {**protocol, "protocolVersion": 7, "instruments": instruments}
        return [e for e in validate_protocol(doc) if "after each picture" in e]

    gaze = {"recorders": ["gaze"], "surveys": [survey]}
    assert problems(gaze) == []
    assert problems({**gaze, "surveys": [{**survey, "id": "mine"}]}) == []
    written = {**survey, "items": [{"id": "why", "text": "Why?", "write": "line"}]}
    assert problems({**gaze, "surveys": [written]})
    assert problems({**gaze, "tern": protocol["instruments"]["tern"]})


def test_v6_round_trip_and_legacy_versions_remain_untyped(pilot_doc, write_protocol):
    v6 = load_protocol(EXAMPLE)
    assert load_protocol(write_protocol(v6)) == v6
    for version in range(1, 6):
        doc = copy.deepcopy(pilot_doc)
        doc["protocolVersion"] = version
        if version <= 3:
            doc["instruments"]["kite"] = doc["instruments"].pop("tern")
        doc["measures"] = ["Task completion time"]
        assert not validate_protocol(doc)
        loaded = load_protocol(write_protocol(doc))
        assert normalized_measures(loaded)[0]["legacy"]
        assert loaded["measures"] == ["Task completion time"]
        assert (
            derive_overlay_settings(loaded, "P01", loaded["conditions"][0])[
                "tern.session.durationMinutes"
            ]
            == loaded["session"]["durationMinutes"]
        )
        assert producer_capabilities(loaded)["tern"]["configured"]


@pytest.mark.parametrize(
    "change",
    [
        lambda p: p.update(measures=["Old free text"]),
        lambda p: p["measures"][0].update(instrument="missing"),
        lambda p: p["measures"][0].update(analysisRecipe="not-in-plan"),
        lambda p: p["measures"][0].update(rq="RQ-99"),
        lambda p: p["measures"].append(p["measures"][0].copy()),
        lambda p: p["instruments"]["surveys"][0]["items"][0]["scale"].update(max=0),
        lambda p: p["covariate"].update(instrument="raw-tlx"),
        lambda p: p["instruments"]["surveys"][0]["items"][0]["scale"].update(
            max=float("nan")
        ),
        lambda p: p["tasks"][0].update(description="changed without updating hash"),
        lambda p: p["toolVersions"].update(missing={"tool": "copilot"}),
    ],
)
def test_invalid_typed_links_scales_covariates_and_hashes_are_rejected(change):
    doc = load_protocol(EXAMPLE)
    change(doc)
    assert validate_protocol(doc)


def test_shipped_instrument_scoring_reverse_missing_and_scale_checks():
    instruments = {i["id"]: i for i in shipped_instruments()}
    sus = instruments["sus"]
    best = {i["id"]: 1 if i.get("reverse") else 5 for i in sus["items"]}
    assert score_survey(sus, best) == 100
    assert score_survey(sus, dict.fromkeys(best, 3)) == 50
    assert score_survey(sus, {}) is None
    assert score_survey(sus, {**best, "sus_1": 6}) is None
    tlx = instruments["raw-tlx"]
    assert score_survey(tlx, {i["id"]: 50 for i in tlx["items"]}) == 50
    assert score_survey(tlx, {i["id"]: 55 for i in tlx["items"]}) is None
    # Rated a perfect performance with no load: zero workload, TLX direction.
    calm = {i["id"]: 100 if i["id"] == "performance" else 0 for i in tlx["items"]}
    assert score_survey(tlx, calm) == 0
    check = instruments["session-check"]
    assert score_survey(check, {"ai_use": 0, "comprehension": 5}) is None
    assert "Unvalidated" in instruments["pre-task-skill"]["validation"]
    assert all(
        i.get("source") and i.get("licence") and i.get("validation")
        for i in instruments.values()
    )


def test_bfi_2_xs_follows_the_published_extra_short_key():
    xs = {i["id"]: i for i in shipped_instruments()}["bfi-2-xs"]
    # Soto & John (2017): E 1R 6 11, A 2 7R 12, C 3R 8R 13, N 4 9 14R, O 5 10R 15.
    assert [n for n, item in enumerate(xs["items"], 1) if item["reverse"]] == [
        1,
        3,
        7,
        8,
        10,
        14,
    ]
    assert [len(group["items"]) for group in xs["scales"]] == [3] * 5
    high = {i["id"]: 1 if i["reverse"] else 5 for i in xs["items"]}
    assert set(score_survey_scales(xs, high).values()) == {5}
    assert score_survey(xs, high) is None  # domains only, no total


def test_hashes_are_content_addressed_and_lineage_never_pools():
    original = load_protocol(EXAMPLE)
    rerun = copy.deepcopy(original)
    rerun["rerunOf"] = content_hash(original)
    rerun["toolVersions"]["tool-version-a"]["version"] = "recorded-test-version"
    assert content_hash(original) != content_hash(rerun)
    assert provenance(original)["measureSet"]["sha256"] == content_hash(
        original["measures"]
    )
    assert (
        version_record(original["tasks"][0])["sha256"]
        == original["tasks"][0]["contentHash"]
    )
    compared = compare_designs(original, rerun)
    assert not compared["pooled"]
    assert next(f for f in compared["fields"] if f["field"] == "toolVersions")[
        "changed"
    ]
