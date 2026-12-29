"""The guide opens from the app, built or not."""

from fastapi.testclient import TestClient
from middleware.app import create_app
from middleware.settings import Settings


def test_the_guide_is_served_when_built_and_read_on_github_otherwise(tmp_path):
    web, guide = tmp_path / "web", tmp_path / "site"
    for page in (web, guide, guide / "platform/planning"):
        page.mkdir(parents=True)
        (page / "index.html").write_text(f"<html><body>{page.name}</body></html>")

    def client(guide_dist):
        settings = Settings(
            db_path=tmp_path / "db.sqlite3",
            data_dir=tmp_path / "data",
            spa_dist=web,
            guide_dist=guide_dist,
            auth="none",
        )
        return TestClient(create_app(settings), follow_redirects=False)

    built = client(guide)
    assert "site" in built.get("/guide/").text
    assert "planning" in built.get("/guide/platform/planning/").text
    assert built.get("/guide/nowhere/").status_code == 404
    elsewhere = client(tmp_path / "missing")
    for page, file in (
        ("", "index.md"),
        ("platform/", "platform/index.md"),
        ("platform/planning/", "platform/planning.md"),
    ):
        answer = elsewhere.get(f"/guide/{page}")
        assert answer.status_code == 307
        assert answer.headers["location"].endswith(f"/blob/main/docs/{file}")
