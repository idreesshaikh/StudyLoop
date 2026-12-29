"""Paragraphs from arXiv's LaTeXML HTML, and the frozen passage sample.

A passage is one outermost ``ltx_para`` block with its section path. Tables,
figures, footnotes, the bibliography and navigation are skipped; inline math is
replaced by its ``alttext``. Sampling takes up to ``LEXICON_PER_PAPER``
paragraphs that match a measurement lexicon (preferring method-like sections)
and ``RANDOM_PER_PAPER`` other paragraphs, so every metric can also be reported
on passages the lexicon did not pick.
"""

from __future__ import annotations

import hashlib
import random
import re
from html.parser import HTMLParser

LEXICON_PER_PAPER = 8
RANDOM_PER_PAPER = 3
MIN_WORDS, MAX_WORDS = 25, 400

MEASURE_LEXICON = re.compile(
    r"measur|metric|questionnaire|survey|likert|\bscale\b|nasa|\btlx\b|\bsus\b|"
    r"completion time|time to (?:complete|solve|finish)|time (?:taken|spent)|"
    r"correctness|accuracy|pass(?:ed)? (?:the )?(?:unit )?tests|test cases|"
    r"acceptance rate|accept(?:ed|ance)|telemetry|\blogg?(?:ed|s|ing)\b|"
    r"interview|think[- ]aloud|eye[- ]?track|self[- ]report|\brated?\b|rating|"
    r"trust|usefulness|satisfaction|workload|cognitive load|complexity|"
    r"vulnerab|quiz|pre-?test|post-?test|recorded|we collected|personality",
    re.IGNORECASE,
)
METHOD_HEADING = re.compile(
    r"method|study|experiment|design|procedure|measure|participant|data collection|"
    r"setup|protocol|instrument|evaluation|metric|variable",
    re.IGNORECASE,
)

_SKIP_CLASSES = frozenset(
    {
        "ltx_bibliography",
        "ltx_table",
        "ltx_figure",
        "ltx_tabular",
        "ltx_note",
        "ltx_toclist",
        "ltx_tocentry",
        "ltx_page_header",
        "ltx_page_footer",
        "ltx_authors",
        "ltx_dates",
        "ltx_listing",
        "ltx_algorithm",
    }
)
_SKIP_TAGS = {
    "script",
    "style",
    "nav",
    "header",
    "footer",
    "table",
    "figure",
    "svg",
    "button",
}
_VOID = {"br", "img", "hr", "meta", "link", "input", "wbr", "source", "col"}


class _LaTeXML(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, str]] = []  # (tag, role)
        self.headings: dict[int, str] = {}
        self.heading_level: int | None = None
        self.heading_buf: list[str] = []
        self.para_buf: list[str] | None = None
        self.paragraphs: list[tuple[str, str]] = []
        self.skip = 0

    def _path(self) -> str:
        return " > ".join(self.headings[k] for k in sorted(self.headings))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _VOID:
            return
        cls = dict(attrs).get("class") or ""
        classes = set(cls.split())
        role = ""
        if self.skip or tag in _SKIP_TAGS or classes & _SKIP_CLASSES:
            role = "skip"
            self.skip += 1
        elif tag == "math":
            role = "skip"
            self.skip += 1
            alt = dict(attrs).get("alttext")
            if alt and self.para_buf is not None:
                self.para_buf.append(f" {alt} ")
        elif tag in {"h1", "h2", "h3", "h4", "h5", "h6"} and "ltx_title" in classes:
            role = "heading"
            self.heading_level = int(tag[1])
            self.heading_buf = []
        elif "ltx_abstract" in classes:
            self.headings = {2: "Abstract"}
        elif "ltx_para" in classes and self.para_buf is None:
            role = "para"
            self.para_buf = []
        self.stack.append((tag, role))

    def handle_endtag(self, tag: str) -> None:
        if tag in _VOID or not any(t == tag for t, _ in self.stack):
            return
        while self.stack:
            open_tag, role = self.stack.pop()
            if role == "skip":
                self.skip -= 1
            elif role == "heading" and self.heading_level is not None:
                text = " ".join("".join(self.heading_buf).split())
                level = self.heading_level
                self.headings = {k: v for k, v in self.headings.items() if k < level}
                if text and level > 1:  # h1 is the paper title
                    self.headings[level] = text
                self.heading_level = None
            elif role == "para" and self.para_buf is not None:
                text = " ".join("".join(self.para_buf).split())
                if text:
                    self.paragraphs.append((self._path(), text))
                self.para_buf = None
            if open_tag == tag:
                break

    def handle_data(self, data: str) -> None:
        if self.skip:
            return
        if self.heading_level is not None:
            self.heading_buf.append(data)
        elif self.para_buf is not None:
            self.para_buf.append(data)


def paragraphs(html: str) -> list[dict]:
    parser = _LaTeXML()
    parser.feed(html)
    parser.close()
    return [
        {"index": i, "section": section, "text": text}
        for i, (section, text) in enumerate(parser.paragraphs)
    ]


def passage_id(arxiv_id: str, index: int) -> str:
    return hashlib.sha256(f"{arxiv_id}|{index}".encode()).hexdigest()[:16]


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def eligible(paras: list[dict]) -> list[dict]:
    """Paragraphs MeasureMap samples from: 25-400 words, outside the reference
    and acknowledgement sections. The model is evaluated on these only."""
    return [
        p
        for p in paras
        if MIN_WORDS <= len(p["text"].split()) <= MAX_WORDS
        and not p["section"].lower().startswith(("references", "acknowledg"))
    ]


def sample(
    paper: dict, paras: list[dict], *, seed: str = "measure-map-1"
) -> list[dict]:
    """The frozen per-paper sample; deterministic for a given paper and seed."""
    usable = eligible(paras)
    digest = hashlib.sha256(f"{seed}|{paper['arxivId']}".encode()).digest()
    rng = random.Random(digest)  # noqa: S311 - sampling, not security
    lexicon = [p for p in usable if MEASURE_LEXICON.search(p["text"])]
    rng.shuffle(lexicon)
    lexicon.sort(key=lambda p: not METHOD_HEADING.search(p["section"]))
    chosen = lexicon[:LEXICON_PER_PAPER]
    rest = [p for p in usable if p not in chosen]
    others = rng.sample(rest, min(RANDOM_PER_PAPER, len(rest)))
    rows = [
        _row(paper, p, stratum)
        for stratum, group in (("lexicon", chosen), ("random", others))
        for p in group
    ]
    return sorted(rows, key=lambda r: r["paragraphIndex"])


def _row(paper: dict, p: dict, stratum: str) -> dict:
    return {
        "passageId": passage_id(paper["arxivId"], p["index"]),
        "arxivId": paper["arxivId"],
        "version": paper.get("version"),
        "title": paper["title"],
        "section": p["section"],
        "paragraphIndex": p["index"],
        "text": p["text"],
        "textSha256": text_hash(p["text"]),
        "stratum": stratum,
    }


def extra_sample(
    papers: list[tuple[dict, list[dict]]],
    taken: set[tuple[str, int]],
    *,
    lexicon: int,
    other: int,
    seed: str = "measure-map-extra-1",
) -> list[dict]:
    """More paragraphs from the given papers for distillation, none sampled before.

    ``lexicon`` paragraphs that match the measure lexicon (method sections first,
    as in :func:`sample`) and ``other`` that do not, taken one per paper in turn
    so that no paper dominates. Deterministic for a seed. Strata are
    ``extra-lexicon`` and ``extra-random``.
    """
    pools: dict[str, list[tuple[dict, list[dict]]]] = {"lexicon": [], "random": []}
    for paper, paras in papers:
        digest = hashlib.sha256(f"{seed}|{paper['arxivId']}".encode()).digest()
        rng = random.Random(digest)  # noqa: S311 - sampling, not security
        usable = [
            p for p in eligible(paras) if (paper["arxivId"], p["index"]) not in taken
        ]
        lex = [p for p in usable if MEASURE_LEXICON.search(p["text"])]
        rest = [p for p in usable if not MEASURE_LEXICON.search(p["text"])]
        rng.shuffle(lex)
        lex.sort(key=lambda p: not METHOD_HEADING.search(p["section"]))
        rng.shuffle(rest)
        pools["lexicon"].append((paper, lex))
        pools["random"].append((paper, rest))
    rows = []
    for stratum, quota in (("lexicon", lexicon), ("random", other)):
        queues = sorted(
            ((paper, list(group)) for paper, group in pools[stratum] if group),
            key=lambda q: hashlib.sha256(
                f"{seed}|{stratum}|{q[0]['arxivId']}".encode()
            ).hexdigest(),
        )
        picked = 0
        while picked < quota and any(group for _, group in queues):
            for paper, group in queues:
                if picked == quota:
                    break
                if group:
                    rows.append(_row(paper, group.pop(0), f"extra-{stratum}"))
                    picked += 1
    return rows
