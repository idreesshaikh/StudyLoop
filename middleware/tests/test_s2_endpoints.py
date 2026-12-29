"""
Each S2 helper builds the request the official OpenAPI documents describe
(graph/v1 and recommendations/v1 swagger.json), on stubbed transports.
"""

from __future__ import annotations

import urllib.parse

import pytest
from middleware.db import S2Cache, make_session_factory

from middleware import semantic_scholar as s2


def _split(url: str) -> tuple[str, dict]:
    parts = urllib.parse.urlsplit(url)
    return parts.path, {k: v[0] for k, v in urllib.parse.parse_qs(parts.query).items()}


PAPER = {
    "paperId": "abc",
    "title": "A synthetic paper",
    "externalIds": {"ArXiv": "2601.00001"},
    "year": 2026,
}


def test_relevance_search_caps_limit_and_drops_hyphens():
    seen = []

    def fetch(url):
        seen.append(url)
        return {"total": 1, "data": [PAPER, {"title": "no id"}]}

    papers = s2.search("AI-assisted pair-programming", limit=500, fetch=fetch)
    path, params = _split(seen[0])
    assert path == "/graph/v1/paper/search"
    # "Hyphenated query terms yield no matches"; limit "Must be <= 100".
    assert params["query"] == "AI assisted pair programming"
    assert params["limit"] == "100"
    assert "publicationDate" in params["fields"].split(",")
    assert [p["paperId"] for p in papers] == ["abc"]
    assert s2.search("   ", fetch=fetch) == [] and len(seen) == 1


def test_bulk_search_uses_the_documented_parameters_only():
    path, params = _split(
        s2.bulk_search_url("copilot", since="2026-10-01", until="2026-11-01")
    )
    assert path == "/graph/v1/paper/search/bulk"
    assert params == {
        "query": "copilot",
        "publicationDateOrYear": "2026-10-01:2026-11-01",
        "fields": s2.SEARCH_FIELDS,
        "sort": "publicationDate:desc",
    }
    with pytest.raises(s2.SemanticScholarError):
        s2.search_bulk("q", since="a", until="b", fetch=lambda url: [])


def test_edges_log_a_failing_kind_and_keep_the_others(caplog):
    def fetch(url):
        if "forpaper" in url:
            raise s2.SemanticScholarError("HTTP 429", status=429)
        if "/references" in url:
            return {"data": [{"citedPaper": PAPER}]}
        return {"data": []}

    edges = s2.fetch_edges("arxiv:2302.06590", fetch=fetch)
    assert [e["paperRef"] for e in edges["references"]] == ["arxiv:2601.00001"]
    assert edges["recommendations"] == [] and "recommendations" in caplog.text


def test_a_cached_answer_is_used_again(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(
        s2, "get_json", lambda url: calls.append(url) or {"n": len(calls)}
    )
    factory = make_session_factory(tmp_path / "cache.sqlite3")
    url = f"{s2.GRAPH_API}/paper/x"
    with factory() as s:
        assert s2.cached_get(s, url, now="2026-11-01T00:00:00Z") == {"n": 1}
        # Unflushed rows count as cached within the session.
        assert s2.cached_get(s, url, now="2026-11-01T00:00:00Z") == {"n": 1}
        s.commit()
    with factory() as s:
        assert s2.cached_get(s, url, now="2027-01-01T00:00:00Z") == {"n": 1}
        assert s.query(S2Cache).count() == 1
    assert len(calls) == 1
