"""PDF text and title extraction for paper ingest."""

import io
import logging
import re

import pypdf

logging.getLogger("pypdf").setLevel(logging.ERROR)  # it notes every oddity in a file

# The number arXiv prints in a paper's margin, and a DOI as publishers print it.
_ARXIV = re.compile(r"arXiv:\s?(\d{4}\.\d{4,5})", re.IGNORECASE)
_DOI = re.compile(r"\b10\.\d{4,9}/[-._;()/:a-z0-9]+[a-z0-9]", re.IGNORECASE)


def extract(content: bytes) -> dict | None:
    """
    Read a PDF: ``{title, text, firstPage, refs}``, or None when it can't be opened.
    ``refs`` are the paper refs printed on the first page, likeliest first.
    """
    try:
        doc = pypdf.PdfReader(io.BytesIO(content))
        pages = [page.extract_text() for page in doc.pages]
        title = str((doc.metadata.title if doc.metadata else "") or "").strip()
    except Exception:  # noqa: BLE001 - a damaged or locked file fails in many ways
        return None
    first = pages[0] if pages else ""
    text = "\n\n".join(pages).strip()
    return {
        "title": title or _title_guess(text),
        "text": text,
        "firstPage": first,
        "refs": [f"arxiv:{number}" for number in _ARXIV.findall(first)[:1]]
        + [f"doi:{doi.lower()}" for doi in _DOI.findall(first)[:1]],
    }


def _title_guess(text: str) -> str:
    """First substantial line as a title guess (metadata-free PDFs)."""
    for line in text.splitlines():
        line = line.strip()
        if len(line) >= 12 and not line.isdigit() and not _ARXIV.match(line):
            return line[:300]
    return ""
