"""The product catalog connects supported outcomes to declared capture and analysis."""

import copy

import analysis.recipes  # noqa: F401 - registers recipes
import pytest
from analysis.core import REGISTRY
from protocol.measure_catalog import (
    apply_catalog_measures,
    measure_catalog,
    recorders_for,
    suggest_measures,
)
from protocol.measures import shipped_instruments
from protocol.questionnaires import score_survey

from protocol import measure_catalog as catalog_module


def draft(design="within-subjects"):
    return {
        "protocolVersion": 5,
        "participants": {"design": design},
        "researchQuestions": [
            {"id": "RQ-1", "text": "Does AI assistance change developer outcomes?"}
        ],
        "instruments": {},
        "analysisPlan": [],
        "measures": [{"catalogId": "E1"}, {"catalogId": "S1"}],
    }


def test_catalog_has_unique_concise_measures_with_registered_recipes():
    catalog = measure_catalog()
    ids = {row["id"] for row in catalog}
    assert len(ids) == len(catalog)
    assert {i for i in ids if i.startswith("S")} == {f"S{n}" for n in range(1, 47)}
    assert {f"E{index}" for index in range(1, 11)} <= ids
    for row in catalog:
        for recipe in row["recipeByDesign"].values():
            assert recipe is None or recipe in REGISTRY


def test_personality_profile_names_only_scales_the_instrument_scores():
    profile = next(row for row in measure_catalog() if row["id"] == "S45")
    survey = next(
        row for row in shipped_instruments() if row["id"] == profile["instrument"]
    )
    assert set(profile["fields"]) == {
        f"survey_response.scoreGroups.{scale['id']}" for scale in survey["scales"]
    }


def test_existing_catalog_ids_keep_their_instruments():
    catalog = {row["id"]: row for row in measure_catalog()}
    for ident in ("S1", "S2", "S3", "S4", "S5", "S8"):
        assert catalog[ident]["instrument"] == "raw-nasa-tlx"
    assert catalog["S6"]["instrument"] == "legacy-tlx-inspired"
    for ident in ("S11", "S12", "S13", "S14", "S15", "S31"):
        assert catalog[ident]["instrument"] == "bfi-2"


@pytest.mark.parametrize(
    "design,recipe",
    [
        ("within-subjects", "paired-nonparametric"),
        ("between-subjects", "two-group-nonparametric"),
    ],
)
def test_accepted_catalog_measures_declare_capture_surveys_and_design_matched_recipes(
    design, recipe
):
    protocol = draft(design)
    assert apply_catalog_measures(protocol) == []
    assert protocol["protocolVersion"] == 6
    assert protocol["measures"][0]["analysisRecipe"] == recipe
    assert protocol["measures"][1]["fields"] == [
        "survey_response.responses.mental_demand"
    ]
    assert protocol["instruments"]["taskHarness"]["enabled"] is True
    assert protocol["instruments"]["surveys"][0]["id"] == "raw-nasa-tlx"
    assert {recipe, "typed-measures"} <= set(protocol["analysisPlan"][0]["recipes"])
    assert protocol["measureSetVersion"]


def test_catalog_is_returned_as_a_copy_and_does_not_mutate_existing_survey_wording():
    catalog = measure_catalog()
    catalog[0]["construct"] = "changed"
    assert measure_catalog()[0]["construct"] == "mental demand"
    protocol = draft()
    apply_catalog_measures(protocol)
    protocol["instruments"]["surveys"][0]["items"][0]["text"] = "Researcher wording"
    protocol["measures"].append({"catalogId": "S2"})
    assert apply_catalog_measures(protocol) == []
    assert (
        protocol["instruments"]["surveys"][0]["items"][0]["text"]
        == "Researcher wording"
    )
    assert len(protocol["instruments"]["surveys"]) == 1


@pytest.fixture()
def no_paired_pass_rate(monkeypatch):
    """A catalogue where test success has no within-subjects analysis."""
    rows = copy.deepcopy(measure_catalog())
    next(r for r in rows if r["id"] == "E2")["recipeByDesign"]["within-subjects"] = None
    monkeypatch.setattr(catalog_module, "measure_catalog", lambda: rows)


def test_pass_rates_are_analysed_in_both_designs():
    for design in ("within-subjects", "between-subjects"):
        protocol = draft(design)
        protocol["measures"] = [{"catalogId": "E2"}]
        assert apply_catalog_measures(protocol) == []
        assert protocol["measures"][0]["analysisRecipe"] == "two-proportion"


def test_unsupported_design_analysis_does_not_silently_upgrade(no_paired_pass_rate):
    protocol = draft()
    protocol["measures"] = [{"catalogId": "E2"}]
    before = copy.deepcopy(protocol)
    problems = apply_catalog_measures(protocol)
    assert problems and "design" in problems[0]
    assert protocol == before


def test_unknown_free_text_does_not_get_an_invented_measure():
    protocol = draft()
    protocol["measures"].append("sense of agency")
    before = copy.deepcopy(protocol)
    assert apply_catalog_measures(protocol)
    assert protocol == before


def test_suggestions_match_aliases_and_abstain_for_unknown_constructs():
    result = suggest_measures("time pressure", "within-subjects")
    assert result["suggestions"][0]["id"] == "S36"
    assert result["method"] == "catalog-aliases"
    assert result["calibrated"] is False
    assert result["abstain"] is False

    def top(text):
        return suggest_measures(text, "within-subjects")["suggestions"][0]["id"]

    assert top("conscientiousness") == "S13"
    assert top("reported AI use") == "S32"
    assert top("raw TLX") == "S8"
    assert top("adapted raw TLX") == "S39"
    assert top("Do people trust the AI?") == "S46"
    assert suggest_measures("sense of agency", "within-subjects")["abstain"] is True
    assert (
        suggest_measures("productivity perception", "between-subjects")["suggestions"]
        == []
    )


def test_a_name_being_typed_finds_measures_by_the_start_of_a_word():
    def found(text, **options):
        matches = suggest_measures(text, "within-subjects", **options)["suggestions"]
        return {match["id"] for match in matches}

    assert found("workload", typed=True) == {"S8", "S39"}
    assert found("fixat", typed=True) == {"E11", "E12"}
    assert found("agency", typed=True) == found("ti", typed=True) == set()
    # In a sentence only a whole name counts.
    assert found("workload") == set()


def test_unsupported_design_stays_visible_but_is_not_selectable(no_paired_pass_rate):
    result = suggest_measures("test success", "within-subjects")
    assert result["suggestions"][0]["designCompatible"] is False
    assert result["abstain"] is True


def test_prior_skill_is_a_covariate_and_never_an_outcome_recipe():
    protocol = draft()
    protocol["measures"].append({"catalogId": "S10"})
    assert apply_catalog_measures(protocol) == []
    assert protocol["covariate"] == {
        "instrument": "pre-task-skill",
        "field": "pre_task_covariate.score",
        "timing": "pre-task",
    }
    assert all(
        measure["instrument"] != "pre-task-skill" for measure in protocol["measures"]
    )


def test_a_recorder_that_does_instead_brings_no_other_one():
    def recorded(*declared, ident="E17"):
        protocol = draft()
        protocol["measures"] = [{"catalogId": ident}]
        protocol["instruments"] = {"recorders": list(declared)} if declared else {}
        assert apply_catalog_measures(protocol) == []
        return protocol["instruments"]["recorders"]

    assert recorded() == recorded("browser") == ["browser"]
    assert recorded("agents") == ["agents"]  # their logs hold the prompts
    assert recorded("agents", ident="E18") == ["agents", "browser"]
    assert recorders_for(["E17", "E18"], ["agents"]) == ["browser"]
    assert recorders_for(["E17"], ["agents"]) == []


def test_trust_in_the_ai_is_the_mean_of_its_three_statements():
    survey = next(row for row in shipped_instruments() if row["id"] == "s-tias")
    assert score_survey(survey, {"confident": 5, "reliable": 6, "trust": 7}) == 6
    assert score_survey(survey, {"confident": 5, "reliable": 6}) is None


def test_malformed_catalog_ids_are_reported_without_a_crash():
    protocol = draft()
    protocol["measures"] = [{"catalogId": []}]
    before = copy.deepcopy(protocol)
    assert apply_catalog_measures(protocol)
    assert protocol == before


def test_a_disabled_producer_cannot_be_presented_as_capturing_an_outcome():
    protocol = draft()
    protocol["instruments"]["taskHarness"] = {"enabled": False}
    before = copy.deepcopy(protocol)
    assert any("disabled" in problem for problem in apply_catalog_measures(protocol))
    assert protocol == before


def test_time_on_task_needs_only_the_screen_recorded():
    for text in ("time on task", "completion time", "recording length"):
        found = suggest_measures(text, "within-subjects")["suggestions"]
        assert [row["id"] for row in found] == ["E14"], text
    protocol = {**draft(), "measures": [{"catalogId": "E14"}]}
    assert apply_catalog_measures(protocol) == []
    assert protocol["instruments"]["recorders"] == ["screen"]
    assert protocol["measures"][0]["fields"] == ["session.durationMinutes"]


def test_perceived_duration_is_not_suggested_as_a_timer():
    result = suggest_measures("perceived task completion time", "between-subjects")
    assert result["abstain"] is True
    assert result["suggestions"] == []


def test_gaze_measures_bring_their_recorders_and_the_format_that_has_them():
    protocol = {**draft(), "measures": [{"catalogId": "E1"}, {"catalogId": "E12"}]}
    assert apply_catalog_measures(protocol) == []
    assert protocol["protocolVersion"] == 7
    assert protocol["instruments"]["recorders"] == ["gaze", "intellij"]
    gaze = protocol["measures"][1]
    assert (gaze["instrument"], gaze["analysisRecipe"]) == ("gaze", "gaze-by-condition")
    # Asking again adds nothing twice.
    protocol["measures"].append({"catalogId": "E11"})
    assert apply_catalog_measures(protocol) == []
    assert protocol["instruments"]["recorders"] == ["gaze", "intellij"]


def test_gaze_measures_are_found_by_the_words_researchers_use():
    for text in ("eye tracking", "gaze", "visual attention"):
        found = suggest_measures(text, "within-subjects")["suggestions"]
        assert found[0]["instrument"] == "gaze", text
