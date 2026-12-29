"""Candidate papers and their text, fetched politely from arXiv and cached.

Everything fetched is cached under the caller's work directory (an ignored
``.research-artifacts`` folder), so reruns make no requests for papers already
seen. arXiv asks automated clients for at most one request every three seconds.
"""

from __future__ import annotations

import gzip
import json
import re
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable
from pathlib import Path

USER_AGENT = "studyloop-measure-mapping/0.1 (research; +https://arxiv.org/help/api)"
API_URL = "https://export.arxiv.org/api/query?id_list={ids}&max_results={n}"
HTML_URL = "https://arxiv.org/html/{id}"
ATOM = {"a": "http://www.w3.org/2005/Atom"}
POLITE_DELAY = 3.1

ARXIV_ID = re.compile(r"(\d{4}\.\d{4,5})(?:v\d+)?")
TITLE_PREFILTER = re.compile(
    r"developer|programmer|programming|software engineer|copilot|coding assistant|"
    r"code assistant|pair program|student|novice|user study|controlled experiment|"
    r"empirical study|field study|participants|interview|survey|vibe cod|"
    r"ai-assisted|llm-assisted|human-ai|code review|coding agent",
    re.IGNORECASE,
)

Fetch = Callable[[str], tuple[int, bytes]]


def http_get(url: str, timeout: float = 60.0) -> tuple[int, bytes]:
    request = urllib.request.Request(  # noqa: S310 - fixed https URLs
        url, headers={"User-Agent": USER_AGENT}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, b""


def candidates(index_path: Path, readme_path: Path) -> list[dict]:
    """Tier-A papers (hand-chosen) and title-filtered tier-B arXiv papers."""
    seen: dict[str, dict] = {}
    for match in re.finditer(
        r"\[([^\]]+)\]\(https://arxiv\.org/abs/([^)]+)\)",
        readme_path.read_text("utf-8"),
    ):
        found = ARXIV_ID.search(match.group(2))
        if found:
            seen.setdefault(
                found.group(1),
                {"arxivId": found.group(1), "title": match.group(1), "tier": "A"},
            )
    index = json.loads(index_path.read_text("utf-8"))
    for row in index.get("tierB", []):
        ref = row.get("ref", "")
        found = ARXIV_ID.search(ref) if ref.startswith("arxiv:") else None
        if found and TITLE_PREFILTER.search(row.get("title") or ""):
            seen.setdefault(
                found.group(1),
                {"arxivId": found.group(1), "title": row["title"], "tier": "B"},
            )
    return sorted(seen.values(), key=lambda r: r["arxivId"])


def parse_atom(xml: bytes) -> list[dict]:
    # arXiv's feed never declares a DTD; refusing one rules out entity expansion
    # (XXE, billion laughs) without another dependency.
    if b"<!DOCTYPE" in xml or b"<!ENTITY" in xml:
        raise ValueError("refusing an Atom feed that declares a DTD or entities")
    root = ET.fromstring(xml)  # noqa: S314 - DTDs refused above
    rows = []
    for entry in root.findall("a:entry", ATOM):
        ident = entry.findtext("a:id", default="", namespaces=ATOM)
        found = ARXIV_ID.search(ident)
        if not found:
            continue
        rows.append(
            {
                "arxivId": found.group(1),
                "version": ident.rsplit("/", 1)[-1],
                "title": " ".join(entry.findtext("a:title", "", ATOM).split()),
                "abstract": " ".join(entry.findtext("a:summary", "", ATOM).split()),
                "published": entry.findtext("a:published", "", ATOM),
            }
        )
    return rows


def fetch_metadata(
    ids: Iterable[str],
    cache: Path,
    *,
    fetch: Fetch = http_get,
    delay: float = POLITE_DELAY,
    batch: int = 50,
) -> dict[str, dict]:
    """Title, abstract and version per id; cached as one JSON file per paper."""
    cache.mkdir(parents=True, exist_ok=True)
    wanted = [i for i in dict.fromkeys(ids) if not (cache / f"{i}.json").exists()]
    for start in range(0, len(wanted), batch):
        chunk = wanted[start : start + batch]
        status, body = fetch(API_URL.format(ids=",".join(chunk), n=len(chunk)))
        if status == 200:
            for row in parse_atom(body):
                (cache / f"{row['arxivId']}.json").write_text(json.dumps(row))
        if delay:
            time.sleep(delay)
    return {p.stem: json.loads(p.read_text("utf-8")) for p in cache.glob("*.json")}


def fetch_html(
    arxiv_id: str, cache: Path, *, fetch: Fetch = http_get, delay: float = POLITE_DELAY
) -> str | None:
    """The LaTeXML rendering of a paper, or None if arXiv has none."""
    cache.mkdir(parents=True, exist_ok=True)
    hit, miss = cache / f"{arxiv_id}.html.gz", cache / f"{arxiv_id}.missing"
    if hit.exists():
        return gzip.decompress(hit.read_bytes()).decode("utf-8", "replace")
    if miss.exists():
        return None
    status, body = fetch(HTML_URL.format(id=arxiv_id))
    if delay:
        time.sleep(delay)
    if status != 200 or b"ltx_page_main" not in body:
        miss.write_text(str(status))
        return None
    hit.write_bytes(gzip.compress(body))
    return body.decode("utf-8", "replace")
