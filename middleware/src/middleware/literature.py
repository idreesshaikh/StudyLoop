"""The literature library: published studies with people, and the search over them.

Semantic Scholar is asked for everything the venues in ``literature_sources.json``
published since 2000. A paper joins the library when its abstract says that people took
part. A new server fills its library in the background and searches what it has
meanwhile; from then on it asks once a day for what is new. Nobody has to pick papers by
hand, so the library stays as current as its fields.
"""

from __future__ import annotations

import json
import logging
import math
import re
import threading
from datetime import UTC, date, datetime, timedelta
from importlib import resources

from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from middleware import db, semantic_scholar
from middleware.db import (
    CORPUS_STUDY_ID,
    LiteratureSource,
    Paper,
    PaperEdge,
    insert,
)
from middleware.settings import ROOT, literature_setting

log = logging.getLogger(__name__)

SOURCE = "library"
_SINCE = "2000"
#: Papers often reach Semantic Scholar, or get their abstract, weeks after they appear.
_LATE = timedelta(days=45)
_DAY_S, _RETRY_S = 86_400.0, 3_600.0

# ---------------------------------------------------------- which papers belong here

_WHO = (
    "participants|people|users|students|developers|programmers|subjects|adults|children"
    "|patients|volunteers|observers|readers|drivers|respondents|learners|teachers"
    "|experts|novices|professionals|practitioners|engineers|pupils|undergraduates"
    "|clinicians|physicians|radiologists|nurses|workers|employees|players|listeners"
    "|women|men|individuals|informants|crowdworkers|adolescents|teenagers|infants"
    "|parents|caregivers|consumers|customers|bilinguals"
)
_ONES = {
    word: n
    for n, word in enumerate(
        re.findall(
            r"\w+",
            """one two three four five six seven eight nine ten eleven twelve thirteen
            fourteen fifteen sixteen seventeen eighteen nineteen""",
        ),
        start=1,
    )
}
_TENS = {
    word: 10 * n
    for n, word in enumerate(
        re.findall(r"\w+", "twenty thirty forty fifty sixty seventy eighty ninety"),
        start=2,
    )
}
#: The number counts something else: "seven themes on teachers".
_NOT_THEM = (
    r"(?:(?<!groups )(?<!pairs )(?<!teams )of|on|for|by|in|to|that|which|where|as|has"
    r"|have|is)(?![\w-])"
)
_DIGITS = r"\d{1,3}(?:,\d{3})+|\d+"
_SPELT = (
    rf"(?:{'|'.join(_TENS)})(?:[- \u2010\u2011](?:{'|'.join(_ONES)}))?"
    rf"|{'|'.join(_ONES)}"
)
_COUNT = re.compile(
    rf"(?<![\w\u2010\u2011-])(?<!one in )(?P<n>{_DIGITS}|{_SPELT})\s+"
    rf"(?!years?|%)(?:(?!{_NOT_THEM})[a-z][\w’'\u2010\u2011-]*\s+){{0,3}}?(?:{_WHO})\b(?!['’]s)"
    rf"|\bn\s*=\s*(?P<eq>{_DIGITS})",
    re.IGNORECASE,
)
#: Small studies on the way to the one a paper is about.
_TRY_OUT = re.compile(r"\b(?:formative|pilot|preliminary|need-?finding)", re.IGNORECASE)
_PEOPLE = re.compile(
    r"\bparticipants?\b|\buser (?:study|studies|experiment|evaluation|test)"
    r"|\bcontrolled (?:experiment|(?:user )?study)|\beye[- ]track|\beye movements?"
    r"|\bwithin[- ](?:subject|participant)|\bbetween[- ](?:subject|participant|group)"
    r"|\bgaze\b|\bfixation",
    re.IGNORECASE,
)
_STUDY = r"(?:design|experiment|study|trial)\b"
_WITHIN = re.compile(
    r"\bwithin[-\u2010\u2011](?:subjects?|participants?)\b(?! varia)"
    rf"|\bwithin (?:subjects?|participants?) {_STUDY}|\bwithin- and\b"
    rf"|\bcounterbalanced|\brepeated[- ]measures {_STUDY}|\bcross-?over {_STUDY}",
    re.IGNORECASE,
)
_BETWEEN = re.compile(
    r"\bbetween[-\u2010\u2011](?:subjects?|participants?|groups?)\b"
    r"(?! (?:varia|differ))"
    rf"|\bbetween (?:subjects?|participants?|groups?) {_STUDY}"
    rf"|\b(?:{_WHO}) were (?:then )?random(?:ly|i[sz]ed)"
    r"|\brandomly assigned to (?:either|one of|the (?:control|experimental|interv))"
    rf"|\brandomi[sz]ed controlled {_STUDY}",
    re.IGNORECASE,
)


def _value(said: str) -> int:
    words = re.split(r"[-\u2010\u2011\s]+", said.lower().replace(",", ""))
    if words[0].isdigit():
        return int(words[0])
    return sum(_TENS.get(word) or _ONES[word] for word in words)


def people(abstract: str) -> str:
    """Who took part, in the abstract's own words ("35 medical students").

    Of several, those beside the design it names, then the first who didn't only
    try something out.
    """
    named = _WITHIN.search(abstract) or _BETWEEN.search(abstract)

    def rank(found: re.Match) -> tuple[bool, bool]:
        start, end = found.span()
        between = ""
        if named:
            between = abstract[min(end, named.end()) : max(start, named.start())]
        return (
            bool(re.search(r"[.!?]\s", between)),
            bool(_TRY_OUT.search(re.split(r"[.!?]\s", abstract[:start])[-1])),
        )

    counts = [
        found
        for found in _COUNT.finditer(abstract)
        if 4 <= (count := _value(found["n"] or found["eq"])) <= 1_000_000
        and not 1990 <= count <= 2035
    ]
    if not counts:
        return ""
    best = min(counts, key=rank)
    said = [best[0]]
    if best["eq"] and best[0][0] == "n":  # one of the groups: "(n = 16) ... (n = 14)"
        rest = re.split(r"[.!?]\s", abstract[best.end() :])[0]
        said += [f[0] for f in _COUNT.finditer(rest) if f["eq"]]
    return ", ".join(" ".join(one.split()) for one in said)


def design(abstract: str) -> str:
    """ "within" or "between", if the abstract says one of the two."""
    within, between = _WITHIN.search(abstract), _BETWEEN.search(abstract)
    if bool(within) == bool(between):
        return ""
    return "within" if within else "between"


def takes_people(abstract: str) -> bool:
    return bool(_PEOPLE.search(abstract) or people(abstract))


# ------------------------------------------------------------------ keeping it current


def sources() -> list[dict]:
    """The venues, one entry each, the most general fields first."""
    fields = json.loads(
        resources.files("middleware")
        .joinpath("literature_sources.json")
        .read_text("utf-8")
    )
    return [
        {
            "name": venue,
            "about": field.get("about")
            or 'participants | study | experiment | users | "eye tracking"',
            "since": field.get("since", _SINCE),
        }
        for field in fields
        for venue in field["venues"]
    ]


def refresh(session_factory, *, today: date | None = None, stop=None) -> int:
    """Ask every venue not asked today for its new papers. Each venue is saved as soon
    as it is read, so an interrupted run goes on where it stopped. Returns how many
    venues could not be read."""
    today = today or datetime.now(UTC).date()
    failed = 0
    for source in sources():
        if stop is not None and stop.is_set():
            break
        with session_factory() as s:
            row = s.get(LiteratureSource, source["name"])
            if row is not None and row.until >= today.isoformat():
                continue
            since = source["since"]
            if row is not None:
                since = (date.fromisoformat(row.until) - _LATE).isoformat()
        try:
            _read(session_factory, source, since=since, until=today.isoformat())
        except semantic_scholar.SemanticScholarError as problem:
            log.warning("literature: %s: %s", source["name"], problem)
            failed += 1
    return failed


def _read(session_factory, source: dict, *, since: str, until: str) -> None:
    token, seen = None, 0
    while True:
        page = semantic_scholar.search_bulk(
            source["about"],
            venue=source["name"],
            since=since,
            until=until,
            token=token,
        )
        found = [p for p in page.get("data") or [] if isinstance(p, dict)]
        with session_factory() as s:
            store(s, found)
            s.commit()
        seen += len(found)
        token = page.get("token")
        if not token or not found:
            break
    with session_factory() as s:
        s.merge(LiteratureSource(name=source["name"], until=until))
        s.commit()
    log.info("literature: %s: %d papers read", source["name"], seen)


def store(s: Session, papers: list[dict]) -> int:
    """Add the papers about studies with people, or update what is known of them."""
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    rows = {}
    for paper in papers:
        abstract = " ".join((paper.get("abstract") or "").split())
        if not paper.get("title") or len(abstract) < 200 or not takes_people(abstract):
            continue
        known = semantic_scholar.normalize_paper(paper)
        rows[known["paperRef"]] = {
            "study_id": CORPUS_STUDY_ID,
            "paper_ref": known["paperRef"],
            "title": " ".join(known["title"].split()),
            "authors": known["authors"],
            "year": known["year"],
            "venue": known["venue"],
            "abstract": abstract,
            "doi": known["doi"],
            "arxiv_id": known["arxivId"],
            "url": known["url"],
            "s2_id": known["s2Id"],
            "item_type": "paper",
            "citation_count": known["citationCount"],
            "tier": "",
            "source": SOURCE,
            "added_at": now,
        }
    values = list(rows.values())
    for start in range(0, len(values), 200):
        added = insert(s, Paper).values(values[start : start + 200])
        s.execute(
            added.on_conflict_do_update(
                index_elements=["study_id", "paper_ref"],
                set_={
                    name: added.excluded[name]
                    for name in ("title", "year", "venue", "abstract", "citation_count")
                },
            )
        )
    return len(values)


def count(s: Session) -> int:
    return (
        s.scalar(select(func.count()).select_from(Paper).where(Paper.source == SOURCE))
        or 0
    )


# ------------------------------------------------------------------------- searching

_COMMON = frozenset(
    re.findall(
        r"\w+",
        """a an and are as at be been by can compare compared comparing comparison could
        condition conditions did difference differences different do does each effect
        effects experiment find for from had has have how i if in into is it its less
        make many me measure more my not of on one or our out participant participants
        people person same should some study studies task tasks than that the their them
        there these they this those to two use used user users using version versions
        want was we were what when where whether which while who will with within
        without would you your""",
    )
)
_TITLE, _ABSTRACT = 4.0, 1.0
_CANDIDATES = 120


def _words(query: str) -> list[str]:
    found = re.findall(r"[^\W_]+", query.casefold())
    return [w for w in dict.fromkeys(found) if w not in _COMMON and len(w) > 1][:24]


def _stem(word: str) -> str:
    """Close to what the index does, to count which words a paper has."""
    for end in ("ations", "ation", "ings", "ing", "ness", "ies", "ed", "es", "s", "y"):
        if word.endswith(end) and len(word) - len(end) >= 3:
            return word[: -len(end)]
    return word


def _candidates(s: Session, words: list[str]) -> list[tuple[Paper, float]]:
    if db.PG_FTS_AVAILABLE:
        found = s.execute(
            text(
                "SELECT id, ts_rank(search_vector, q) AS score "
                "FROM papers, to_tsquery('english', :q) q "
                "WHERE source = :library AND search_vector @@ q "
                "ORDER BY score DESC LIMIT :n"
            ),
            {"q": " | ".join(words), "library": SOURCE, "n": _CANDIDATES},
        ).all()
    else:
        found = s.execute(
            text(
                "SELECT papers.id, -bm25(papers_fts, :t, :a) AS score "
                "FROM papers_fts JOIN papers ON papers.id = papers_fts.rowid "
                "WHERE papers_fts MATCH :q AND papers.source = :library "
                "ORDER BY score DESC LIMIT :n"
            ),
            {
                "q": " OR ".join(f'"{word}"' for word in words),
                "t": _TITLE,
                "a": _ABSTRACT,
                "library": SOURCE,
                "n": _CANDIDATES,
            },
        ).all()
    score = {row[0]: row[1] for row in found}
    rows = s.scalars(select(Paper).where(Paper.id.in_(score)))
    return [(paper, score[paper.id]) for paper in rows]


def search(s: Session, query: str, *, limit: int = 5) -> list[tuple[Paper, float]]:
    """The papers that share most with ``query``, each with the share of its words they
    have. A paper needs at least two of them: one word in common is no kinship."""
    words = _words(query)
    if not words:
        return []
    stems = {_stem(word) for word in words}
    this_year = datetime.now(UTC).year
    ranked = []
    for paper, score in _candidates(s, words):
        has = {_stem(w) for w in _words(f"{paper.title} {paper.abstract}"[:4000])}
        share = len(stems & has) / len(stems)
        if len(stems & has) < min(2, len(stems)):
            continue
        cited = math.log10(1 + (paper.citation_count or 0))
        recent = math.exp(-max(0, this_year - (paper.year or 2000)) / 6)
        ranked.append(
            (score * (0.5 + share) * (1 + 0.08 * cited + 0.2 * recent), share, paper)
        )
    ranked.sort(key=lambda row: (-row[0], row[2].paper_ref))
    return [(paper, share) for _, share, paper in ranked[:limit]]


#: Three papers with most of the words make a live search unnecessary.
_CLOSE, _ENOUGH = 0.75, 3
_asked: set[str] = set()


def find(
    s: Session,
    query: str,
    *,
    study_id: str | None = None,
    limit: int = 5,
    abstract: int = 700,
) -> list[dict]:
    """Studies like the one ``query`` describes, with the start of their abstracts."""
    found = search(s, query, limit=limit)
    held = set(
        s.scalars(select(Paper.paper_ref).where(Paper.study_id == study_id))
        if study_id
        else ()
    )
    return [
        {
            **about(paper),
            "authors": paper.authors or [],
            "identifier": _identifier(paper),
            "abstract": _start(paper.abstract, abstract),
            "citationCount": paper.citation_count,
            "people": people(paper.abstract),
            "design": design(paper.abstract),
            "inStudy": paper.paper_ref in held,
        }
        for paper, _ in found
    ]


def look_up(s: Session, query: str) -> threading.Thread | None:
    """Ask Semantic Scholar about ``query`` when the library has little on it, without
    waiting for the answer. What comes back joins the library."""
    words = " ".join(_words(query)[:8])
    close = sum(share >= _CLOSE for _, share in search(s, query, limit=_ENOUGH))
    if not words or close >= _ENOUGH or words in _asked or not allowed():
        return None
    _asked.add(words)
    bind = s.get_bind()

    def ask() -> None:
        try:
            papers = semantic_scholar.search(words, limit=100)
            with Session(bind) as own:
                store(own, papers)
                own.commit()
        except Exception as problem:  # noqa: BLE001
            # The message may carry the words, which are one study's business.
            log.info("live literature search failed: %s", type(problem).__name__)
            _asked.discard(words)

    asking = threading.Thread(target=ask, name="literature-search", daemon=True)
    asking.start()
    return asking


def about(paper: Paper) -> dict:
    venue = (paper.venue or "").strip()
    return {
        "ref": paper.paper_ref,
        "title": paper.title,
        "year": paper.year,
        "venue": "arXiv preprint" if venue.lower() in ("arxiv.org", "arxiv") else venue,
    }


def paper(s: Session, ref: str) -> Paper | None:
    """The library's record of a paper, else the one a study added."""
    return s.scalar(
        select(Paper)
        .where(Paper.paper_ref == ref)
        .order_by(Paper.study_id != CORPUS_STUDY_ID, Paper.id)
        .limit(1)
    )


def _identifier(paper: Paper) -> str:
    if paper.doi:
        return f"doi:{paper.doi.removeprefix('doi:')}"
    if paper.arxiv_id:
        return f"arXiv:{paper.arxiv_id.removeprefix('arxiv:')}"
    return "" if paper.paper_ref.startswith("corpus:") else paper.paper_ref


def _start(text_: str, limit: int) -> str:
    if len(text_) <= limit:
        return text_
    return text_[:limit].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"


# ------------------------------------------------------------- filling it, on a server

_SEEDS = ROOT / "docs" / "papers" / "README.md"
_SEED = re.compile(r"^\|\s*`([^`]+)`\s*\|\s*(.+?)\s*\|\s*(\d{4})\s*\|\s*(.+?)\s*\|\s*$")
_LINK = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")


def seeds() -> list[dict]:
    """The papers the templates cite, from the table in ``docs/papers/README.md``."""
    found = []
    for line in _SEEDS.read_text("utf-8").splitlines() if _SEEDS.exists() else ():
        if (row := _SEED.match(line)) is None or row[1].lower() == "file":
            continue
        link = _LINK.search(row[2])
        url = link[2] if link else ""
        found.append(
            {
                "study_id": CORPUS_STUDY_ID,
                "paper_ref": f"corpus:{row[1]}",
                "title": (link[1] if link else row[2]).lstrip("★ ").strip(),
                "year": int(row[3]),
                "abstract": row[4],
                "arxiv_id": url.partition("arxiv.org/abs/")[2].strip("/"),
                "doi": url.partition("doi.org/")[2].strip("/"),
                "url": url,
                "item_type": "paper",
                "tier": "A",
                "source": "docs/papers/README.md",
                "added_at": "",
            }
        )
    return found


def plant(s: Session) -> None:
    """Add the seeds, and take out papers of the library's earlier forms."""
    s.execute(
        delete(Paper).where(
            Paper.study_id == CORPUS_STUDY_ID, Paper.source != SOURCE, Paper.tier != "A"
        )
    )
    s.execute(delete(PaperEdge).where(PaperEdge.study_id == CORPUS_STUDY_ID))
    if rows := seeds():
        s.execute(
            insert(s, Paper)
            .values(rows)
            .on_conflict_do_nothing(index_elements=["study_id", "paper_ref"])
        )


def allowed() -> bool:
    """``MIDDLEWARE_LITERATURE=0`` keeps a server from asking Semantic Scholar."""
    return literature_setting() is not False


def keep_current(session_factory) -> threading.Event:
    """Fill the library in the background and ask for new papers once a day, until the
    returned event is set."""
    stop = threading.Event()

    def run() -> None:
        wait = 0.0
        while not stop.wait(wait):
            try:
                with session_factory() as s:
                    plant(s)
                    s.commit()
                wait = _RETRY_S if refresh(session_factory, stop=stop) else _DAY_S
            except Exception:
                log.exception("literature: the library could not be updated")
                wait = _RETRY_S

    threading.Thread(target=run, name="literature", daemon=True).start()
    return stop


def status(s: Session) -> dict:
    """How far the library is, for whoever looks for papers in it."""
    read = list(s.scalars(select(LiteratureSource.until)))
    return {
        "papers": count(s),
        "venues": len(sources()),
        "venuesRead": len(read),
        "updated": max(read, default=""),
    }
