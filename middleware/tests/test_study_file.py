"""A study can be exported as one file and started again from it."""

import pytest
import yaml
from fastapi.testclient import TestClient
from middleware.export_bundle import protocol_yaml
from middleware.study_file import read_study_file, study_file
from test_enrollment_routes import _install_parallel_protocol

from middleware import template_registry

STUDIES = "/studies"
TOKENS = "/studies/pilot/enrollment/tokens"


@pytest.fixture
def protocol() -> dict:
    made = template_registry.instantiate_template("two-group-rct-v1", {})["protocol"]
    made["study"] = {
        "id": "first",
        "title": "Reading code with hints",
        "researchers": ["Someone Else"],
        "ethicsRef": "EK-2026-01",
    }
    return made


def _start(client: TestClient, text: object, name: str = ""):
    return client.post(STUDIES, json={"name": name, "studyFile": text})


def _seed(client: TestClient, study_id: str) -> dict:
    from middleware.db import Study, make_session_factory

    with make_session_factory(client.db_path)() as s:
        return yaml.safe_load(s.get(Study, study_id).seed_protocol)


def test_a_new_study_starts_with_the_design_but_not_the_approval(
    client_designed: TestClient, protocol: dict
):
    made = _start(client_designed, yaml.safe_dump(protocol, sort_keys=False))
    assert made.status_code == 200, made.text
    seed = _seed(client_designed, made.json()["id"])
    assert seed["study"]["title"] == "Reading code with hints"
    assert "ethicsRef" not in seed["study"]
    assert "Someone Else" not in str(seed)
    for part in ("conditions", "tasks", "measures", "analysisPlan", "instruments"):
        assert seed.get(part) == protocol.get(part)


def test_a_new_study_takes_place_somewhere_else(protocol: dict):
    protocol["protocolVersion"] = 7
    protocol["participants"]["places"] = ["Hamburg", "Christchurch"]
    assert "places" not in read_study_file(yaml.safe_dump(protocol))["participants"]


def test_a_typed_name_wins(client_designed: TestClient, protocol: dict):
    made = _start(client_designed, yaml.safe_dump(protocol), "Our replication")
    seed = _seed(client_designed, made.json()["id"])
    assert seed["study"]["title"] == "Our replication"


def test_the_exported_file_starts_a_study(client_designed: TestClient):
    file = client_designed.get("/studies/pilot/study-file")
    assert file.status_code == 200
    assert file.headers["content-disposition"].endswith('-study.yaml"')
    assert _start(client_designed, file.text).status_code == 200


def test_a_download_is_named_after_the_study_as_it_is_called_now(
    client_designed: TestClient,
):
    for name, file in {
        "Müdigkeit beim Lesen": "mudigkeit-beim-lesen",
        "疲劳": "pilot",  # nothing left of it for a file name: its ID
    }.items():
        client_designed.patch("/studies/pilot", json={"name": name}).raise_for_status()
        for path, ending in {
            "study-file": "study.yaml",
            "conversation/export": "design-history.json",
        }.items():
            said = client_designed.get(f"/studies/pilot/{path}").headers
            assert f'filename="{file}-{ending}"' in said["content-disposition"]


def test_the_file_says_who_got_which_condition(client_designed: TestClient):
    """StudyGaze can't know a drawn condition; an order it computes by itself."""
    links = {"count": 3, "grain": "participant"}

    def exported() -> list:
        text = client_designed.get("/studies/pilot/study-file").text
        return list(yaml.safe_load_all(text))

    client_designed.post(TOKENS, json=links)
    assert len(exported()) == 1  # everyone works in every condition
    for link in client_designed.get(TOKENS).json():
        client_designed.delete(f"{TOKENS}/{link['id']}")

    protocol = _install_parallel_protocol(client_designed)
    assert exported() == [protocol]
    made = client_designed.post(TOKENS, json=links).json()
    client_designed.delete(f"{TOKENS}/{made[1]['id']}")
    drawn = {link["participantId"]: link["condition"] for link in (made[0], made[2])}
    assert exported() == [protocol, {"drawnConditions": drawn}]


def test_who_got_which_condition_stays_behind(
    client_designed: TestClient, protocol: dict
):
    text = study_file(protocol, {"P01": protocol["conditions"][0]}).decode()
    assert text.startswith(protocol_yaml(protocol).decode())
    made = _start(client_designed, text)
    assert made.status_code == 200, made.text
    assert "drawnConditions" not in _seed(client_designed, made.json()["id"])


@pytest.mark.parametrize(
    "text",
    [
        None,
        "",
        "just words",
        "a: [",
        "- 1\n- 2",
        "study: {title: x}",
        "x" * 1_000_001,
        "protocolVersion: 7\nstudy: {}\na: &a [1,1,1,1,1,1,1,1,1,1]\n"
        + "".join(
            f"{new}: &{new} [{','.join([f'*{old}'] * 10)}]\n"
            for old, new in zip("abcde", "bcdef", strict=True)
        ),
    ],
)
def test_other_files_are_refused_in_words(client_designed: TestClient, text):
    refused = _start(client_designed, text)
    assert refused.status_code == 422
    assert "isn’t a StudyLoop study file" in refused.json()["detail"]


def test_a_damaged_study_file_names_its_first_problem(
    client_designed: TestClient, protocol: dict
):
    del protocol["conditions"]
    refused = _start(client_designed, yaml.safe_dump(protocol))
    assert refused.status_code == 422
    assert "conditions" in refused.json()["detail"]
