"""The notebook in a study's data download: the one ``analysis notebook`` writes."""

import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient
from middleware.app import create_app
from middleware.settings import Settings

STUDY = "notebook-study"


def _protocol_yaml() -> str:
    import yaml

    from middleware import template_registry

    out = template_registry.instantiate_template("two-group-rct-v1", {"studyId": STUDY})
    return yaml.safe_dump(out["protocol"], sort_keys=False)


@pytest.fixture()
def client(tmp_path):
    settings = Settings(
        db_path=tmp_path / "notebook.sqlite3",
        data_dir=tmp_path / "data",
        port=8000,
        spa_dist=tmp_path / "no-dist",
    )
    tc = TestClient(create_app(settings))
    tc.db_url = f"sqlite:///{settings.db_path}"
    tc.post("/studies", json={"name": STUDY})
    return tc


def _seed_draft(client) -> None:
    from middleware.db import ProtocolDraftRow, make_session_factory

    factory = make_session_factory(client.db_url)
    with factory() as s:
        s.add(ProtocolDraftRow(study_id=STUDY, yaml=_protocol_yaml()))
        s.commit()


def test_a_study_without_a_protocol_has_no_notebook(client):
    res = client.get(f"/studies/{STUDY}/data-bundle")
    with zipfile.ZipFile(io.BytesIO(res.content)) as zf:
        assert "notebook.ipynb" not in zf.namelist()


def test_the_exported_notebook_actually_validates(client):
    """
    The route's output, not just the library function, has to open in Jupyter  -  an
    empty
    dataset (no sessions run yet) is the common case for a study that has only just been
    set up.
    """
    import nbformat

    _seed_draft(client)
    res = client.get(f"/studies/{STUDY}/data-bundle")
    with zipfile.ZipFile(io.BytesIO(res.content)) as zf:
        doc = json.loads(zf.read("notebook.ipynb"))
    nbformat.validate(nbformat.from_dict(doc))


def test_the_downloaded_notebook_loads_its_dataset_as_shipped(
    client, tmp_path, monkeypatch
):
    """Its load and timeline cells run from the unzipped folder, even with no
    sessions yet."""
    _seed_draft(client)
    res = client.get(f"/studies/{STUDY}/data-bundle")
    with zipfile.ZipFile(io.BytesIO(res.content)) as zf:
        zf.extractall(tmp_path)
    doc = json.loads((tmp_path / "notebook.ipynb").read_text())
    code = ["".join(c["source"]) for c in doc["cells"] if c["cell_type"] == "code"]
    monkeypatch.chdir(tmp_path)
    namespace: dict = {}
    for source in code[:2]:
        exec(compile(source, "notebook", "exec"), namespace)  # noqa: S102
    assert namespace["dataset"].study_id == STUDY
