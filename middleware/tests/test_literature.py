"""The library of published studies: what gets in, and what a search finds."""

import threading
from datetime import date

import pytest
from middleware.db import CORPUS_STUDY_ID, Paper, make_session_factory
from middleware.settings import Settings
from sqlalchemy import select, text

from middleware import literature, semantic_scholar

_REST = (
    " We report what they did, how long it took them and what they thought of it." * 3
)


def _raw(name: str, title: str, abstract: str, **more) -> dict:
    return {
        "paperId": name,
        "title": title,
        "abstract": abstract + _REST,
        "year": 2024,
        "venue": "CHI",
        "citationCount": 3,
        "externalIds": {"DOI": f"10.1/{name}"},
        "authors": [{"name": "Ada Example"}],
        **more,
    }


MENUS = _raw(
    "menus",
    "Radial and Linear Menus Compared",
    "In a within-subjects experiment, twenty-four participants chose items from menus.",
)
DARK = _raw(
    "dark",
    "Reading in Dark Mode",
    "Students were randomly assigned to read in dark mode or in light mode (N = 80).",
)
THEORY = _raw("theory", "A Calculus of Menus", "We prove two theorems about trees.")


@pytest.fixture()
def factory(tmp_path):
    return make_session_factory(tmp_path / "library.sqlite3")


@pytest.fixture()
def library(factory):
    with factory() as s:
        literature.store(s, [MENUS, DARK, THEORY])
        s.commit()
        yield s


@pytest.mark.parametrize(
    ("abstract", "found"),
    [
        ("A user study with 16 participants showed", "16 participants"),
        ("Twenty-five blind people took part", "Twenty-five blind people"),
        ("an online experiment (N = 1,204) with", "N = 1,204"),
        ("We interviewed 35 medical students", "35 medical students"),
        ("a survey of 2019 people", ""),
        ("people aged 18 years", ""),
        ("two experts looked at 300 images", ""),
        (
            "Thirty\u2010six pre\u2010service teachers",
            "Thirty\u2010six pre\u2010service teachers",
        ),
        ("Covid-19 forced many people to stay home", ""),
        ("we found seven themes on teachers", ""),
        ("grouped by six of people's interests", ""),
        ("players in Tokyo (n = 16) and Qiqihar (n = 14) wore it", "n = 16, n = 14"),
        ("A formative study (N=12). Then 24 students used it.", "24 students"),
        ("We asked 90 people. In a within-subjects study 24 took part (N=24).", "N=24"),
    ],
)
def test_who_took_part_is_quoted_from_the_abstract(abstract, found):
    assert literature.people(abstract) == found


@pytest.mark.parametrize(
    ("abstract", "found"),
    [
        ("a within-subjects experiment", "within"),
        ("The order was counterbalanced", "within"),
        ("a between-participants design", "between"),
        ("Children were randomly assigned to one of two groups", "between"),
        ("the difference between participants' answers", ""),
        ("the between-subjects variance was high", ""),
        ("a mixed design, within-subjects and between-subjects", ""),
        ("a within- and between-subjects design", ""),
        ("a 2 x 2 between subjects experiment", "between"),
        ("a within\u2010subjects design", "within"),
        ("We reviewed randomized controlled trials of exercise", ""),
    ],
)
def test_the_design_is_only_named_when_the_abstract_names_one(abstract, found):
    assert literature.design(abstract) == found


def test_only_studies_with_people_join_the_library(library):
    refs = set(library.scalars(select(Paper.paper_ref)))
    assert refs == {"doi:10.1/menus", "doi:10.1/dark"}


def test_a_paper_read_again_is_updated_not_doubled(library):
    literature.store(library, [{**MENUS, "citationCount": 40}])
    library.commit()
    found = literature.search(library, "radial menus")
    assert [paper.citation_count for paper, _ in found] == [40]


def test_a_search_needs_more_than_one_word_in_common(library):
    assert [
        p.paper_ref for p, _ in literature.search(library, "dark mode reading")
    ] == ["doi:10.1/dark"]
    assert literature.search(library, "reading music at the piano") == []
    assert literature.search(library, "how do people use the") == []


def test_what_the_conversation_gets(library):
    library.add(
        Paper(study_id="mine", paper_ref="doi:10.1/menus", title="x", added_at="")
    )
    library.commit()
    (found,) = literature.find(library, "linear menus", study_id="mine")
    assert found["people"] == "twenty-four participants"
    assert found["design"] == "within"
    assert found["inStudy"] is True
    assert found["identifier"] == "doi:10.1/menus"


def test_the_index_follows_the_table(library):
    paper = library.scalar(select(Paper).where(Paper.paper_ref == "doi:10.1/dark"))
    paper.title = "Reading at Night"
    library.commit()
    assert literature.search(library, "night reading")
    library.delete(paper)
    library.commit()
    assert literature.search(library, "night reading") == []
    # FTS5 compares the index with the table and fails if they differ.
    library.execute(
        text("INSERT INTO papers_fts(papers_fts, rank) VALUES ('integrity-check', 1)")
    )


def _venues(monkeypatch, *names):
    rows = [{"name": name, "about": "x", "since": "2000"} for name in names]
    monkeypatch.setattr(literature, "sources", lambda: rows)


def test_filling_goes_on_where_it_stopped_and_later_asks_only_for_news(
    factory, monkeypatch
):
    _venues(monkeypatch, "CHI", "UIST")
    asked = []

    def bulk(query, *, venue, since, until, token=None):
        asked.append((venue, since, token))
        if venue == "UIST" and len(asked) < 4:
            raise semantic_scholar.SemanticScholarError("busy", status=429)
        if venue == "CHI" and token is None and since == "2000":
            return {"data": [MENUS], "token": "more"}
        return {"data": [DARK]}

    monkeypatch.setattr(semantic_scholar, "search_bulk", bulk)
    assert literature.refresh(factory, today=date(2026, 12, 1)) == 1
    assert asked == [
        ("CHI", "2000", None),
        ("CHI", "2000", "more"),
        ("UIST", "2000", None),
    ]
    # The same day: only what failed. A day later: both, from a while before.
    assert literature.refresh(factory, today=date(2026, 12, 1)) == 0
    assert literature.refresh(factory, today=date(2026, 12, 2)) == 0
    assert asked[3:] == [
        ("UIST", "2000", None),
        ("CHI", "2026-10-17", None),
        ("UIST", "2026-10-17", None),
    ]
    with factory() as s:
        assert literature.status(s) == {
            "papers": 2,
            "venues": 2,
            "venuesRead": 2,
            "updated": "2026-12-02",
        }


def test_what_the_library_lacks_is_looked_up_once(library, monkeypatch):
    asked = []

    def search(words, *, limit):
        asked.append(words)
        return [_raw("keys", "Typing on Glass Keyboards", "12 people typed on glass.")]

    monkeypatch.setattr(semantic_scholar, "search", search)
    monkeypatch.setattr(literature, "_asked", set())
    assert literature.look_up(library, "glass keyboards typing") is None  # switched off
    monkeypatch.setenv("MIDDLEWARE_LITERATURE", "1")
    literature.look_up(library, "glass keyboards typing").join(5)
    assert literature.look_up(library, "glass keyboards typing") is None
    assert asked == ["glass keyboards typing"]
    library.rollback()
    assert [p["title"] for p in literature.find(library, "glass keyboards typing")] == [
        "Typing on Glass Keyboards"
    ]


def test_a_failed_look_up_changes_nothing(library, monkeypatch):
    def fail(words, *, limit):
        raise semantic_scholar.SemanticScholarError("down")

    monkeypatch.setattr(semantic_scholar, "search", fail)
    monkeypatch.setattr(literature, "_asked", set())
    monkeypatch.setenv("MIDDLEWARE_LITERATURE", "1")
    literature.look_up(library, "glass keyboards").join(5)
    assert literature.find(library, "glass keyboards") == []
    assert literature._asked == set()


@pytest.mark.parametrize(
    ("said", "database", "fills"),
    [
        ("", "middleware.sqlite3", True),
        ("", "test.sqlite3", False),
        ("1", "test.sqlite3", True),
        ("0", "middleware.sqlite3", False),
    ],
)
def test_which_servers_fill_a_library(monkeypatch, tmp_path, said, database, fills):
    monkeypatch.setenv("MIDDLEWARE_LITERATURE", said)
    assert Settings(db_path=tmp_path / database).library is fills
    assert literature.allowed() is (said != "0")


def test_a_server_plants_what_the_templates_cite_and_clears_what_it_replaced(
    factory, monkeypatch
):
    with factory() as s:
        for ref, tier in (("arxiv:1", "B"), ("corpus:realhumaneval", "A")):
            s.add(
                Paper(
                    study_id=CORPUS_STUDY_ID,
                    paper_ref=ref,
                    tier=tier,
                    title=ref,
                    source="",
                    added_at="",
                )
            )
        s.commit()
    asked = threading.Event()
    monkeypatch.setattr(literature, "refresh", lambda *_, **__: asked.set() or 0)
    stop = literature.keep_current(factory)
    assert asked.wait(5)
    stop.set()
    with factory() as s:
        refs = set(s.scalars(select(Paper.paper_ref)))
        assert (
            "arxiv:1" not in refs and "corpus:metr-early-2025-dev-productivity" in refs
        )
        # The table says why a paper is there; that is no abstract to search or quote.
        assert literature.search(s, "developer productivity measuring impact") == []


def test_the_sources_are_spelled_once():
    names = [source["name"] for source in literature.sources()]
    assert len(names) == len(set(names)) > 40
