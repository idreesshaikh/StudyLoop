"""How ``MIDDLEWARE_DB`` resolves to a database, and how that database is written to."""

from __future__ import annotations

import pytest
from middleware.db import Study, insert
from middleware.settings import Settings
from sqlalchemy import create_engine
from sqlalchemy.orm import Session


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("MIDDLEWARE_DB", raising=False)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("/srv/study.sqlite3", "sqlite:////srv/study.sqlite3"),
        ("relative/study.sqlite3", "sqlite:///relative/study.sqlite3"),
        ("sqlite:////srv/study.sqlite3", "sqlite:////srv/study.sqlite3"),
        ("sqlite:///relative/study.sqlite3", "sqlite:///relative/study.sqlite3"),
    ],
)
def test_a_path_and_its_url_spelling_reach_the_same_database(
    monkeypatch, value, expected
):
    monkeypatch.setenv("MIDDLEWARE_DB", value)
    assert Settings().db_url == expected


def test_postgres_urls_win_and_are_normalised_to_the_psycopg_driver(monkeypatch):
    monkeypatch.setenv("MIDDLEWARE_DB", "/ignored.sqlite3")
    monkeypatch.setenv("DATABASE_URL", "postgres://user:pw@host/db")
    settings = Settings()
    assert settings.db_url == "postgresql+psycopg://user:pw@host/db"
    assert settings.db_path is None


def test_the_default_is_a_relative_file_under_the_data_directory(monkeypatch):
    assert Settings().db_url == "sqlite:///.study-data/middleware.sqlite3"


def test_the_sample_configuration_binds_to_loopback(monkeypatch):
    monkeypatch.setenv("MIDDLEWARE_HOST", "127.0.0.1")
    assert Settings().host == "127.0.0.1"


@pytest.mark.parametrize("url", ["sqlite://", "postgresql+psycopg://nobody@nowhere/x"])
def test_an_insert_is_written_for_the_database_in_use(url):
    """Compiled only: nothing connects."""
    with Session(create_engine(url)) as s:
        stmt = (
            insert(s, Study)
            .values(id="a", updated_at="")
            .on_conflict_do_nothing(index_elements=["id"])
            .returning(Study.id)
        )
        said = str(stmt.compile(s.get_bind()))
        assert type(stmt).__module__.split(".")[2] == s.get_bind().dialect.name
    assert "ON CONFLICT (id) DO NOTHING RETURNING" in said
