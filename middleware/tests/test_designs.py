"""Every design on the Templates page makes a study that can be run and analysed."""

import copy
import re

import analysis.recipes  # noqa: F401 - registers recipes
import pytest
import yaml
from analysis.core import REGISTRY
from analysis.dataset import Dataset
from fastapi.testclient import TestClient
from middleware.app import create_app
from middleware.settings import Settings
from protocol.loader import load_protocol
from protocol.measures import RESULTS
from protocol.questionnaires import questions_of
from protocol.versioning import version_record
from study_helpers import apply_draft

from middleware import designs, study_advice

CATALOGUE = {design["id"]: design for design in designs.catalogue()}
EACH = pytest.mark.parametrize("ident", CATALOGUE)


def _written(protocol: dict) -> dict:
    """The protocol once somebody has said what people do."""
    protocol = copy.deepcopy(protocol)
    for i, task in enumerate(protocol["tasks"], 1):
        task["description"] = f"Find the way to place {i} on the map."
    for survey in protocol["instruments"].get("surveys") or []:
        for item in survey["items"]:
            item["text"] = item["text"].replace("Write ", "About ")
    return protocol


@pytest.fixture
def client(tmp_path):
    settings = Settings(
        db_path=tmp_path / "designs.sqlite3",
        data_dir=tmp_path / "data",
        spa_dist=tmp_path / "no-dist",
        auth="none",
    )
    with TestClient(create_app(settings)) as client:
        yield client


def test_the_page_gets_every_design_with_what_it_says_about_it(client):
    found = client.get("/templates").json()
    assert [design["id"] for design in found] == list(CATALOGUE)
    sections = [design["section"] for design in found]
    assert sorted(sections, key=sections.index) == sections, "sections stand together"
    for design in found:
        for text in (design["title"], design["line"], design["use"], design["watch"]):
            assert text.strip() == text and text, design["id"]
            assert "'" not in text and '"' not in text, "typographic marks only"
        assert design["line"].endswith("."), design["id"]
        assert all(p["url"].startswith("https://") for p in design["papers"])
        assert design["papers"], design["id"]


@EACH
def test_a_design_is_applied_and_planned(client, tmp_path, ident):
    protocol = _written(CATALOGUE[ident]["protocol"])
    path = tmp_path / "protocol.yaml"
    path.write_text(yaml.safe_dump(protocol))
    assert load_protocol(path) == protocol
    study = client.post("/studies", json={"name": ident, "protocol": protocol})
    assert study.status_code == 200, study.text
    sid = study.json()["id"]
    # A design is the study's draft until it is reviewed and applied.
    early = client.post(f"/studies/{sid}/plan", json={"effect": 0.5})
    assert early.status_code == 409, early.text
    apply_draft(client, sid)
    people = protocol["participants"]
    if len(protocol["conditions"]) == 1:
        return  # nothing to compare, so no difference to plan for
    within = people["design"] == "within-subjects"
    asked = {
        "effect": 0.5,
        "design": people["design"],
        "counterbalanced": people["counterbalanced"],
        "measure_id": protocol["measures"][0]["id"],
        "test": "wilcoxon" if within else "mann-whitney",
    }
    plan = client.post(f"/studies/{sid}/plan", json=asked)
    assert plan.status_code == 200, plan.text
    needed = plan.json()["required"]["totalN"]
    if "factors" in protocol:
        depends = {**asked, "interaction": True}
        more = client.post(f"/studies/{sid}/plan", json=depends).json()
        assert more["required"]["totalN"] > 2 * needed > 0
    else:
        refused = client.post(
            f"/studies/{sid}/plan", json={**asked, "interaction": True}
        )
        assert refused.status_code == 422, refused.text


@EACH
def test_a_design_raises_no_concern_that_its_own_warning_leaves_out(ident):
    """What a plan could easily do better is done already in a design."""
    fixes = [c.fix for c in study_advice.concerns(CATALOGUE[ident]["protocol"])]
    assert not any(fixes), fixes


@EACH
def test_only_what_the_researcher_has_to_write_is_unwritten(ident):
    protocol = CATALOGUE[ident]["protocol"]
    tasks = [task["description"] for task in protocol["tasks"]]
    left = designs.unwritten({"tasks": protocol["tasks"]})
    assert left == [text for text in tasks if text.startswith("Write ")]
    # A template that asks something of its own leaves its texts open too.
    assert len(designs.unwritten(protocol)) - len(left) == 4 * (ident == "wrong-advice")
    assert designs.unwritten(_written(protocol)) == []


def test_a_task_of_ones_own_may_start_with_write():
    tasks = [{"description": "Write a function that sorts."}]
    assert designs.unwritten({"tasks": tasks}) == []


def test_the_assistant_asks_about_a_designs_examples():
    protocol = CATALOGUE["two-versions"]["protocol"]
    plan = {
        "conditions": protocol["conditions"],
        "researchQuestions": [q["text"] for q in protocol["researchQuestions"]],
        "tasks": protocol["tasks"],
    }
    assert designs.examples(plan, protocol) == set(plan)
    # The names are a researcher's own when the study didn't start with them.
    assert designs.examples(plan, None) == {"tasks"}
    renamed = {**plan, "conditions": ["Old menu", "New menu"]}
    assert designs.examples(renamed, protocol) == {"tasks"}


def _value(arm: int, person: int, item: dict) -> int | str:
    if "options" in item:
        options = [option["id"] for option in item["options"]]
        return options[(person + arm * person // 3) % len(options)]
    scale = item["scale"]
    steps = int((scale["max"] - scale["min"]) / scale.get("step", 1))
    return scale["min"] + (person + 2 * arm) % (steps + 1) * scale.get("step", 1)


@EACH
def test_the_recorded_analysis_runs_on_data_of_that_design(ident):
    protocol = CATALOGUE[ident]["protocol"]
    paired = protocol["participants"]["design"] == "within-subjects"
    rows = []
    for arm, condition in enumerate(protocol["conditions"]):
        for person in range(8):
            who = f"P{person}" if paired else f"P{arm}-{person}"
            shift = person * 13 + arm * (40 + person)
            base = {
                "sessionId": f"{condition}-{who}",
                "participantId": who,
                "condition": condition,
                "ts": "2026-10-08T12:00:00Z",
                "flags": [],
                "source": "studycode",
            }
            payloads = [
                ("task_outcome", {"firstGreenMs": 1000 + 10 * shift, "passed": True}),
                ("agent_turn", {"role": "assistant", "responseChars": 200 + shift}),
                (
                    "session",
                    {
                        "durationMinutes": 30.0 + shift,
                        "fixationMedianMs": 200.0 + shift,
                        "gazeLossPct": 4.0,
                    },
                ),
            ]
            for survey in protocol["instruments"].get("surveys") or []:
                payloads.append(
                    (
                        "survey_response",
                        {
                            "instrumentId": survey["id"],
                            "instrumentVersion": survey["version"],
                            "instrumentHash": version_record(survey)["sha256"],
                            "responses": {
                                item["id"]: _value(arm, person, item)
                                for item in questions_of(survey["items"])
                            },
                        },
                    )
                )
            rows += [
                {**base, "seq": seq, "type": kind, "payload": payload}
                for seq, (kind, payload) in enumerate(payloads)
            ]
    dataset = Dataset(rows, meta={"protocol": protocol})
    for entry in protocol["analysisPlan"]:
        for recipe in entry["recipes"]:
            result = REGISTRY[recipe].run(dataset)
            assert result.tables, (recipe, result.summary)
            if len(protocol["conditions"]) > 1:
                assert {"test", "tests"} & set(result.tables), (recipe, result.summary)


def test_what_the_researcher_enters_comes_from_the_design():
    entered = {
        ident
        for ident, design in CATALOGUE.items()
        for survey in design["protocol"]["instruments"].get("surveys") or []
        if survey["id"] == RESULTS
    }
    before_after = {"before-after", "before-after-groups"}
    with_ai = {"ai-or-not", "two-ais", "practise-with-ai"}
    assert entered == {"one-version", "reading", "learning"} | before_after | with_ai


def test_the_area_answers_the_question_and_the_statement_adds_to_it():
    protocol = CATALOGUE["areas"]["protocol"]
    assert protocol["mainMeasure"] == "areas-main_message"
    assert len(protocol["measures"]) == 2
    plan = {**_plan("areas"), "mainMeasure": "Share of gaze on Logo"}
    with pytest.raises(designs.DesignError, match="nothing measures"):
        designs.protocol({"id": "areas", "title": "Where people look", "plan": plan})


def test_the_conclusion_rests_on_what_the_question_asks_about():
    """Whether people like something isn't answered by how long they looked."""
    mains = {ident: CATALOGUE[ident]["protocol"]["mainMeasure"] for ident in MAIN}
    assert mains == MAIN


MAIN = {
    "ai-or-not": "results-quality_of_the_work",
    "wrong-advice": "cases-ai_wrong",
    "two-ais": "results-quality_of_the_work",
    "practise-with-ai": "results-test_score",
    "two-versions": "E14",
    "pictures": "statements",
    "reading": "results-correct_answers",
    "groups": "E14",
}


def _plan(ident: str) -> dict:
    groups = yaml.safe_load(designs.FILE.read_text("utf-8"))
    found = {row["id"]: row for group in groups for row in group["designs"]}
    return found[ident]["plan"]


def test_the_guide_lists_every_design_with_the_people_it_needs():
    guide = (designs.ROOT / "docs/platform/templates.md").read_text("utf-8")
    for design in CATALOGUE.values():
        people = design["protocol"]["participants"]["planned"]
        assert f"| {design['title']} | {people} |" in guide, design["id"]


def test_a_design_that_cannot_work_is_named(monkeypatch, tmp_path):
    text = designs.FILE.read_text("utf-8")
    broken = tmp_path / "designs.yaml"
    broken.write_text(re.sub(r"\[E14, S9\]", "[]", text, count=1), "utf-8")
    monkeypatch.setattr(designs, "FILE", broken)
    designs.catalogue.cache_clear()
    try:
        with pytest.raises(designs.DesignError, match="two-versions: "):
            designs.catalogue()
    finally:
        designs.catalogue.cache_clear()
