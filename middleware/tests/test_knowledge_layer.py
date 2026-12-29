"""
Paper ingest, graph assembly, full-text search, and protocol links.
"""

from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from middleware.app import create_app
from middleware.db import CORPUS_STUDY_ID, Paper, make_session_factory
from middleware.route_helpers import study_literature
from middleware.settings import Settings
from sqlalchemy import select

from middleware import literature, semantic_scholar

REPO_ROOT = Path(__file__).resolve().parents[2]
PILOT = REPO_ROOT / "protocol" / "examples" / "pilot-study.yaml"
FROZEN = datetime(2026, 7, 12, 12, 0, 0, tzinfo=UTC)


PENG = {
    "paperId": "peng000",
    "title": "The Impact of AI on Developer Productivity",
    "authors": [{"name": "S. Peng"}],
    "year": 2023,
    "venue": "arXiv",
    "abstract": "A randomized controlled trial of GitHub Copilot on task "
    "completion time. Developers with access finished 55% faster.",
    "externalIds": {"ArXiv": "2302.06590"},
    "citationCount": 400,
}
ZIEGLER = {
    "paperId": "zieg000",
    "title": "Productivity Assessment of Neural Code Completion",
    "authors": [{"name": "A. Ziegler"}],
    "year": 2022,
    "venue": "MAPS",
    "abstract": "Acceptance rate correlates with perceived productivity.",
    "externalIds": {"ArXiv": "2205.06537"},
    "citationCount": 300,
}
NEIGHBOUR = {
    "paperId": "nb00001",
    "title": "A Neighbour Paper on Code Review",
    "year": 2021,
    "externalIds": {"DOI": "10.1000/neighbour"},
    "citationCount": 120,
}


def fake_get_json(url: str):
    """Dispatch recorded S2 responses by URL shape (the one network seam)."""
    if "/paper/search" in url:
        return {"data": [PENG]}
    if "/references" in url:
        return {"data": [{"citedPaper": ZIEGLER}]}
    if "/citations" in url:
        return {"data": [{"citingPaper": NEIGHBOUR}]}
    if "forpaper" in url:
        return {"recommendedPapers": [NEIGHBOUR]}
    if "2302.06590" in url:
        return PENG
    if "2205.06537" in url:
        return ZIEGLER
    raise semantic_scholar.SemanticScholarError(f"no fixture for {url}")


def test_the_library_is_searched_from_a_study(client, monkeypatch):
    asked = []

    def search(words, *, limit):
        asked.append(words)
        said = "In a within-subjects study, 12 people typed on glass keyboards. "
        return [
            {
                "externalIds": {"DOI": "10.1/keys"},
                "title": "Typing on Glass Keyboards",
                "abstract": said + "They were slower than on real keys. " * 6,
                "authors": [{"name": "Kim Keys"}],
                "year": 2024,
                "citationCount": 3,
            }
        ]

    monkeypatch.setattr(semantic_scholar, "search", search)
    monkeypatch.setattr(literature, "_asked", set())
    url = "/studies/pilot-2026/papers/found"
    assert client.get(url, params={"q": "glass keyboards"}).json()["papers"] == []
    monkeypatch.setenv("MIDDLEWARE_LITERATURE", "1")
    body = client.get(url, params={"q": "glass keyboards"}).json()
    assert body["library"] == 1 and asked == ["glass keyboards"]
    (found,) = body["papers"]
    assert (found["people"], found["design"]) == ("12 people", "within")
    assert found["abstract"].count("slower") == 6 and not found["inStudy"]
    client.post("/studies/pilot-2026/papers/from-graph", json={"ref": found["ref"]})
    (again,) = client.get(url, params={"q": "glass keyboards"}).json()["papers"]
    assert again["inStudy"]
    assert client.get(url, params={"q": ""}).status_code == 422


@pytest.fixture()
def client(tmp_path, monkeypatch) -> TestClient:
    monkeypatch.setattr(semantic_scholar, "get_json", fake_get_json)
    settings = Settings(
        db_path=tmp_path / "k.sqlite3",
        data_dir=tmp_path / "data",
        protocol_path=PILOT,
        spa_dist=tmp_path / "no-dist",
    )
    tc = TestClient(create_app(settings, clock=lambda: FROZEN))
    from protocol.loader import load_protocol

    tc.db_path = settings.db_path
    tc.protocol = load_protocol(PILOT)
    return tc


def test_ingest_by_arxiv_id_stores_metadata_and_seeds_links(client):
    res = client.post(
        "/studies/pilot-2026/papers", json={"arxivId": "2302.06590"}
    ).json()
    assert res["paperRef"] == "arxiv:2302.06590"
    assert res["edgesPending"] is True

    papers = client.get("/studies/pilot-2026/papers").json()
    peng = next(p for p in papers if p["paperRef"] == "arxiv:2302.06590")
    assert peng["title"].startswith("The Impact of AI")
    assert peng["citationCount"] == 400
    assert "RQ-P3" in peng["links"] and "RQ-P4" in peng["links"]


def test_ingest_by_doi(client):
    res = client.post("/studies/pilot-2026/papers", json={"doi": "10.1000/neighbour"})
    assert res.status_code == 502


def test_graph_has_ingested_and_suggested_stub_nodes(client):
    client.post("/studies/pilot-2026/papers", json={"arxivId": "2302.06590"})
    graph = client.get("/studies/pilot-2026/papers/graph").json()

    by_ref = {n["paperRef"]: n for n in graph["nodes"]}
    assert by_ref["arxiv:2302.06590"]["ingested"] is True
    assert by_ref["arxiv:2205.06537"]["ingested"] is False
    assert by_ref["doi:10.1000/neighbour"]["ingested"] is False
    assert by_ref["arxiv:2205.06537"]["abstract"] == ZIEGLER["abstract"]
    kinds = {e["kind"] for e in graph["edges"]}
    assert {"references", "citations", "recommendations"} <= kinds


def test_adding_a_suggested_node_regrows_the_graph(client):
    client.post("/studies/pilot-2026/papers", json={"arxivId": "2302.06590"})
    client.post("/studies/pilot-2026/papers", json={"arxivId": "2205.06537"})
    graph = client.get("/studies/pilot-2026/papers/graph").json()
    ziegler = next(n for n in graph["nodes"] if n["paperRef"] == "arxiv:2205.06537")
    assert ziegler["ingested"] is True


def test_adding_a_warmed_suggested_node_does_not_repeat_metadata_fetch(
    client, monkeypatch
):
    client.post("/studies/pilot-2026/papers", json={"arxivId": "2302.06590"})
    monkeypatch.setattr(
        semantic_scholar,
        "fetch_paper",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            semantic_scholar.SemanticScholarError("metadata fetch should not repeat")
        ),
    )
    added = client.post(
        "/studies/pilot-2026/papers/from-graph",
        json={"ref": "arxiv:2205.06537"},
    )
    assert added.status_code == 200, added.text
    paper = next(
        p
        for p in client.get("/studies/pilot-2026/papers").json()
        if p["paperRef"] == "arxiv:2205.06537"
    )
    assert paper["title"] == ZIEGLER["title"]
    assert paper["abstract"] == ZIEGLER["abstract"]


def test_a_removed_paper_is_one_of_the_related_papers_again(client):
    client.post("/studies/pilot-2026/papers", json={"arxivId": "2302.06590"})
    before = client.get("/studies/pilot-2026/papers/graph").json()
    client.post(
        "/studies/pilot-2026/papers/from-graph",
        json={"ref": "arxiv:2205.06537"},
    )
    removed = client.delete("/studies/pilot-2026/papers/arxiv:2205.06537")
    assert removed.status_code == 200, removed.text
    assert client.get("/studies/pilot-2026/papers/graph").json() == before

    # The last paper takes the papers around it along.
    client.delete("/studies/pilot-2026/papers/arxiv:2302.06590")
    after = client.get("/studies/pilot-2026/papers/graph").json()
    assert after["nodes"] == [] and after["edges"] == []


def test_deleting_a_study_copy_preserves_the_librarys_paper(client):
    client.post("/studies/pilot-2026/papers", json={"arxivId": "2302.06590"})
    factory = make_session_factory(client.db_path)
    with factory() as s:
        s.add(
            Paper(
                study_id=CORPUS_STUDY_ID,
                paper_ref="arxiv:2205.06537",
                title=ZIEGLER["title"],
                abstract=ZIEGLER["abstract"],
                added_at=FROZEN.isoformat(),
            )
        )
        s.commit()

    added = client.post(
        "/studies/pilot-2026/papers/from-graph",
        json={"ref": "arxiv:2205.06537"},
    )
    assert added.status_code == 200, added.text
    removed = client.delete("/studies/pilot-2026/papers/arxiv:2205.06537")
    assert removed.status_code == 200, removed.text

    with factory() as s:
        corpus_copy = s.scalar(
            select(Paper).where(
                Paper.study_id == CORPUS_STUDY_ID,
                Paper.paper_ref == "arxiv:2205.06537",
            )
        )
        assert corpus_copy is not None


def test_delete_paper_removes_it_and_its_edges(client):
    client.post("/studies/pilot-2026/papers", json={"arxivId": "2302.06590"})
    client.delete("/studies/pilot-2026/papers/arxiv:2302.06590")
    papers = client.get("/studies/pilot-2026/papers").json()
    assert all(p["paperRef"] != "arxiv:2302.06590" for p in papers)
    graph = client.get("/studies/pilot-2026/papers/graph").json()
    assert all(e["src"] != "arxiv:2302.06590" for e in graph["edges"])


def test_s2_responses_are_cached_offline(client, monkeypatch):
    client.post("/studies/pilot-2026/papers", json={"arxivId": "2302.06590"})
    monkeypatch.setattr(
        semantic_scholar,
        "get_json",
        lambda url: (_ for _ in ()).throw(
            semantic_scholar.SemanticScholarError("offline")
        ),
    )
    graph = client.get("/studies/pilot-2026/papers/graph").json()
    assert any(n["paperRef"] == "arxiv:2205.06537" for n in graph["nodes"])


def test_the_exports_name_the_papers_behind_the_design(client):
    """What the protocol cites and what the researcher linked, as references."""
    ref = "arxiv:2302.06590"
    client.post("/studies/pilot-2026/papers", json={"arxivId": "2302.06590"})
    client.put(
        f"/studies/pilot-2026/papers/{ref}/links",
        json={"targets": ["RQ-P1", "no longer in the protocol"]},
    )
    card = client.get("/studies/pilot-2026/design-card").json()
    protocol = yaml.safe_load(PILOT.read_text())
    assert {p["paperRef"] for p in card["literature"]} == {
        p["paperRef"] for p in protocol["literature"]
    }
    (peng,) = (p for p in card["literature"] if p["paperRef"] == ref)
    assert peng == {
        "paperRef": ref,
        "justifies": ["RQ-P1"],
        "title": PENG["title"],
        "authors": ["S. Peng"],
        "year": 2023,
        "venue": "arXiv",
    }
    said = (
        "- S. Peng (2023). The Impact of AI on Developer Productivity. arXiv. "
        "https://arxiv.org/abs/2302.06590. Supports RQ-P1."
    )
    for path in ("design-card?format=markdown", "preregistration"):
        assert said in client.get(f"/studies/pilot-2026/{path}").text


def test_a_paper_starts_with_the_links_of_its_own_studys_protocol(client):
    """Not those of the protocol the server was started with."""
    study = client.post("/studies", json={"name": "Another study"}).json()["id"]
    client.post(f"/studies/{study}/papers", json={"arxivId": "2302.06590"})
    assert client.get(f"/studies/{study}/papers").json()[0]["links"] == []


def test_adding_a_paper_again_keeps_the_links_as_they_were_left(client):
    ref = "arxiv:2302.06590"
    client.post("/studies/pilot-2026/papers", json={"arxivId": "2302.06590"})
    client.put(f"/studies/pilot-2026/papers/{ref}/links", json={"targets": []})
    client.post("/studies/pilot-2026/papers", json={"arxivId": "2302.06590"})
    assert client.get("/studies/pilot-2026/papers").json()[0]["links"] == []


def test_links_round_trip(client):
    client.post("/studies/pilot-2026/papers", json={"arxivId": "2302.06590"})
    ref = "arxiv:2302.06590"
    client.put(
        f"/studies/pilot-2026/papers/{ref}/links",
        json={"targets": ["metric:parameter_count", "RQ-P4"]},
    )
    papers = client.get("/studies/pilot-2026/papers").json()
    peng = next(p for p in papers if p["paperRef"] == ref)
    assert peng["links"] == ["RQ-P4", "metric:parameter_count"]


def test_a_cited_doi_finds_its_paper_in_either_letter_case(client):
    with make_session_factory(client.db_path)() as s:
        s.add(
            Paper(
                study_id="pilot-2026",
                paper_ref="doi:10.1000/s01(98)",
                title="Eye movements",
                added_at=FROZEN.isoformat(),
            )
        )
        cited = [{"paperRef": "doi:10.1000/S01(98)", "justifies": ["RQ-1"]}]
        (paper,) = study_literature(s, "pilot-2026", {"literature": cited})
    assert (paper["title"], paper["justifies"]) == ("Eye movements", ["RQ-1"])
