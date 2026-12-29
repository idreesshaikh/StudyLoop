"""Citation harvesting must not hold SQLite's write lock across network calls.

Adding a paper starts a background harvest that makes several Semantic Scholar
requests. If the harvest flushes its cache rows before those requests, its session
holds the database's only write lock for as long as the network takes, and any
concurrent writer (approving a protocol, for one) fails with "database is locked".
"""

import sqlite3

from fastapi.testclient import TestClient
from middleware.app import create_app
from middleware.settings import Settings

from middleware import semantic_scholar

ARXIV_ID = "2302.06590"
PAPER = {  # synthetic response shape; no real metadata is asserted
    "paperId": "synthetic-paper",
    "title": "A synthetic paper",
    "externalIds": {"ArXiv": ARXIV_ID},
    "year": 2023,
    "authors": [],
    "abstract": "",
}


def test_harvest_keeps_the_database_writable_during_network_calls(
    tmp_path, monkeypatch
):
    settings = Settings(
        db_path=tmp_path / "lock.sqlite3",
        data_dir=tmp_path / "data",
        port=8000,
        spa_dist=tmp_path / "no-dist",
    )
    client = TestClient(create_app(settings))
    study = client.post("/studies", json={"name": "Lock"}).json()
    with sqlite3.connect(settings.db_path) as setup:
        setup.execute("CREATE TABLE lock_probe (url TEXT)")
    requested: list[str] = []
    blocked: list[str] = []

    def fake_get_json(url: str) -> dict:
        requested.append(url)
        # Another writer while this request is "in flight". Background tasks run
        # on another thread, so each probe opens its own connection.
        probe = sqlite3.connect(settings.db_path, timeout=0.2)
        try:
            probe.execute("INSERT INTO lock_probe VALUES (?)", (url,))
            probe.commit()
        except sqlite3.OperationalError as exc:
            blocked.append(f"{exc}: {url}")
        finally:
            probe.close()
        if "/recommendations/" in url:
            return {"recommendedPapers": []}
        if "/references" in url or "/citations" in url:
            return {"data": []}
        return PAPER

    monkeypatch.setattr(semantic_scholar, "get_json", fake_get_json)

    response = client.post(f"/studies/{study['id']}/papers", json={"arxivId": ARXIV_ID})

    assert response.status_code == 200, response.text
    assert len(requested) >= 3, requested  # metadata plus the graph harvest
    assert blocked == []


def test_a_repeated_url_in_one_session_is_served_from_the_cache(tmp_path, monkeypatch):
    """Rows not yet flushed still count as cached, so the unique URL never repeats."""
    settings = Settings(
        db_path=tmp_path / "repeat.sqlite3",
        data_dir=tmp_path / "data",
        port=8000,
        spa_dist=tmp_path / "no-dist",
    )
    client = TestClient(create_app(settings))
    study = client.post("/studies", json={"name": "Repeat"}).json()
    calls: list[str] = []

    def fake_get_json(url: str) -> dict:
        calls.append(url)
        if "/recommendations/" in url:
            return {"recommendedPapers": []}
        if "/references" in url or "/citations" in url:
            return {"data": []}
        return PAPER

    monkeypatch.setattr(semantic_scholar, "get_json", fake_get_json)
    first = client.post(f"/studies/{study['id']}/papers", json={"arxivId": ARXIV_ID})
    again = client.post(f"/studies/{study['id']}/papers", json={"arxivId": ARXIV_ID})

    assert first.status_code == 200, first.text
    assert again.status_code == 200, again.text
    assert len(calls) == len(set(calls)), calls


def _pdf(*lines: str) -> bytes:
    """The smallest PDF with these lines on its one page."""
    shown = "".join(f"({line}) Tj T* " for line in lines)
    drawn = f"BT /F1 12 Tf 14 TL 72 720 Td {shown}ET"
    parts = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        "/Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(drawn)} >>\nstream\n{drawn}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    file, starts = "%PDF-1.4\n", []
    for number, part in enumerate(parts, start=1):
        starts.append(len(file))
        file += f"{number} 0 obj\n{part}\nendobj\n"
    table = "".join(f"{start:010} 00000 n \n" for start in starts)
    return (
        f"{file}xref\n0 6\n0000000000 65535 f \n{table}"
        f"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{len(file)}\n%%EOF"
    ).encode()


def _upload(tmp_path, monkeypatch, content: bytes, fake):
    settings = Settings(
        db_path=tmp_path / "upload.sqlite3",
        data_dir=tmp_path / "data",
        port=8000,
        spa_dist=tmp_path / "no-dist",
    )
    client = TestClient(create_app(settings))
    study = client.post("/studies", json={"name": "Upload"}).json()
    blocked: list[str] = []

    def fake_get_json(url: str) -> dict:
        probe = sqlite3.connect(settings.db_path, timeout=0.2)
        try:
            probe.execute("BEGIN IMMEDIATE")
            probe.rollback()
        except sqlite3.OperationalError as exc:
            blocked.append(f"{exc}: {url}")
        finally:
            probe.close()
        return fake(url)

    monkeypatch.setattr(semantic_scholar, "get_json", fake_get_json)
    monkeypatch.setattr(semantic_scholar, "MIN_INTERVAL_S", 0)
    answer = client.post(
        f"/studies/{study['id']}/papers/upload",
        files={"file": ("paper.pdf", content, "application/pdf")},
    )
    return answer, blocked


def _graph(url: str) -> dict | None:
    if "/recommendations/" in url:
        return {"recommendedPapers": []}
    if "/references" in url or "/citations" in url:
        return {"data": []}
    return None


def test_a_pdf_is_known_by_the_number_printed_on_it(tmp_path, monkeypatch):
    content = _pdf(f"arXiv:{ARXIV_ID}v1 [cs.SE] 13 Feb 2023", "A Synthetic", "Paper")

    answer, blocked = _upload(
        tmp_path, monkeypatch, content, lambda url: _graph(url) or PAPER
    )

    assert answer.status_code == 200, answer.text
    assert answer.json()["paperRef"] == f"arxiv:{ARXIV_ID}"
    assert answer.json()["edgesPending"] is True
    assert blocked == []


def test_a_pdf_never_takes_the_title_of_another_paper(tmp_path, monkeypatch):
    """The best search hit is often a different paper; the PDF's own page decides."""
    content = _pdf("Notes from our own pilot study")

    answer, _ = _upload(
        tmp_path, monkeypatch, content, lambda url: _graph(url) or {"data": [PAPER]}
    )

    assert answer.status_code == 200, answer.text
    assert answer.json()["title"] == "Notes from our own pilot study"
    assert answer.json()["paperRef"].startswith("pdf:")


def test_a_damaged_pdf_is_refused(tmp_path, monkeypatch):
    answer, _ = _upload(tmp_path, monkeypatch, b"%PDF-1.7 cut off", lambda url: {})

    assert answer.status_code == 422
    assert "can’t be opened" in answer.json()["detail"]
