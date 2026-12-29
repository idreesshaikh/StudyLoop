"""Library API routes."""

import logging
import re
from collections import defaultdict
from hashlib import sha256

from fastapi import (
    BackgroundTasks,
    FastAPI,
    HTTPException,
    Query,
    UploadFile,
)
from protocol.design_card import paper_url
from sqlalchemy import Insert, and_, delete, or_, select
from sqlalchemy.orm import Session

from middleware import (
    literature,
    pdf,
    semantic_scholar,
)
from middleware.db import (
    CORPUS_STUDY_ID,
    Paper,
    PaperEdge,
    PaperLink,
    insert,
)
from middleware.routes.deps import ApiDeps
from middleware.schemas import (
    FromGraphIn,
    PaperIngestIn,
    PaperLinksIn,
)

log = logging.getLogger("middleware.app")


def _title_key(title: str) -> str:
    """A title without its case, punctuation and spacing."""
    return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()


# A search: how many papers it shows, and how many seconds Semantic Scholar has.
_FOUND = 25
_PATIENCE = 8

# What a study's copy of a library paper keeps.
_LIBRARY_FIELDS = (
    "title",
    "authors",
    "year",
    "venue",
    "abstract",
    "doi",
    "arxiv_id",
    "url",
    "item_type",
    "s2_id",
    "citation_count",
    "tier",
)


def register(app: FastAPI, deps: ApiDeps):
    @app.get(
        "/studies/{study_id}/papers",
        dependencies=[deps.study],
    )
    def list_papers(study_id: str, s: Session = deps.db) -> list[dict]:
        """The study's paper set."""

        links_by_ref: dict[str, list[str]] = defaultdict(list)
        for ref, target in s.execute(
            select(PaperLink.paper_ref, PaperLink.target).where(
                PaperLink.study_id == study_id
            )
        ):
            links_by_ref[ref].append(target)
        return [
            {
                "paperRef": p.paper_ref,
                "title": p.title,
                "authors": p.authors,
                "year": p.year,
                "venue": p.venue,
                "abstract": p.abstract,
                "doi": p.doi,
                "arxivId": p.arxiv_id,
                "url": p.url,
                "citationCount": p.citation_count,
                "hasFullText": bool(p.full_text),
                "links": sorted(links_by_ref.get(p.paper_ref, [])),
                "addedAt": p.added_at,
            }
            for p in s.scalars(
                select(Paper).where(Paper.study_id == study_id).order_by(Paper.id)
            )
        ]

    def cached_fetch(s: Session):
        """
        A Semantic Scholar GET wrapped in the DB cache: the graph renders
        offline after the first fetch. A person is usually waiting, so retries stop
        at :data:`semantic_scholar.INTERACTIVE_BUDGET_S`.
        """

        def fetch(url: str) -> object:
            with semantic_scholar.budget(semantic_scholar.INTERACTIVE_BUDGET_S):
                return semantic_scholar.cached_get(s, url, now=deps.now())

        return fetch

    def upsert_paper(s: Session, study_id: str, record: dict, *, source: str) -> None:
        """Insert or update one paper record."""
        ref = record["paperRef"]
        known = {
            "title": record.get("title", ""),
            "abstract": record.get("abstract", ""),
            "s2_id": record.get("s2Id", ""),
            "citation_count": record.get("citationCount"),
            **({"full_text": record["fullText"]} if record.get("fullText") else {}),
        }
        _store_paper(
            s,
            study_id,
            ref,
            {
                **known,
                "authors": record.get("authors", []),
                "year": record.get("year"),
                "venue": record.get("venue", ""),
                "doi": record.get("doi", ""),
                "arxiv_id": record.get("arxivId", ""),
                "url": record.get("url", ""),
                "source": source,
            },
            update=known,
        )

    def _store_paper(
        s: Session, study_id: str, ref: str, values: dict, *, update: dict
    ) -> None:
        """Add a paper to the study, or change ``update`` of one it holds. A new paper
        starts with the links the study's protocol gives it."""
        key = {"study_id": study_id, "paper_ref": ref}
        held = s.scalar(select(Paper.id).filter_by(**key))
        s.execute(
            insert(s, Paper)
            .values(**key, **values, added_at=deps.now())
            .on_conflict_do_update(index_elements=[*key], set_=update)
        )
        if held is not None:
            return
        protocol = deps.resolve_study_protocol(s, study_id) or {}
        for entry in protocol.get("literature", []):
            if entry["paperRef"].lower() == ref.lower():
                s.execute(
                    insert(s, PaperLink)
                    .values(
                        [{**key, "target": target} for target in entry["justifies"]]
                    )
                    .on_conflict_do_nothing(index_elements=[*key, "target"])
                )

    def _add_edges(s: Session, edges: Insert) -> int:
        """Add the edges the study does not have yet, and say how many those were."""
        new = edges.on_conflict_do_nothing(
            index_elements=["study_id", "src_ref", "dst_ref", "kind"]
        )
        return len(s.execute(new.returning(PaperEdge.id)).fetchall())

    def has_citations(ref: str) -> bool:
        """A PDF nobody could match has none to fetch."""
        return ref.startswith(("doi:", "arxiv:", "s2:"))

    def harvest_edges(s: Session, study_id: str, paper_ref: str) -> int:
        """Fetch and store the paper's graph neighbourhood."""
        # Adding the same paper again should be a local idempotent read, not another
        # three remote calls. The persistent response cache handles individual URLs;
        # this guard handles the more common whole-paper repeat.
        if (
            s.scalar(
                select(PaperEdge.id).where(
                    PaperEdge.study_id == study_id,
                    PaperEdge.src_ref == paper_ref,
                    PaperEdge.kind.in_(("references", "citations", "recommendations")),
                )
            )
            is not None
        ):
            return 0
        try:
            edges = semantic_scholar.fetch_edges(paper_ref, fetch=cached_fetch(s))
        except semantic_scholar.SemanticScholarError as exc:
            log.warning("edge harvest failed for %s: %s", paper_ref, exc)
            return 0
        found = [
            {
                "study_id": study_id,
                "src_ref": paper_ref,
                "dst_ref": nb["paperRef"],
                "kind": kind,
                "dst_title": nb.get("title", ""),
                "dst_authors": nb.get("authors") or None,
                "dst_year": nb.get("year"),
                "dst_abstract": nb.get("abstract", ""),
                "dst_citation_count": nb.get("citationCount"),
            }
            for kind, neighbours in edges.items()
            for nb in neighbours
            if nb["paperRef"] != paper_ref
        ]
        return _add_edges(s, insert(s, PaperEdge).values(found)) if found else 0

    def harvest_edges_in_background(study_id: str, paper_ref: str) -> None:
        """Enrich after the paper has already become visible to the researcher."""
        with deps.session_factory() as background_session:
            harvest_edges(background_session, study_id, paper_ref)
            background_session.commit()

    @app.post(
        "/studies/{study_id}/papers",
        dependencies=[deps.study],
    )
    def ingest_paper(
        study_id: str,
        body: PaperIngestIn,
        background_tasks: BackgroundTasks,
        s: Session = deps.db,
    ) -> dict:
        """
        Ingest one paper by arXiv id / DOI: fetch S2 metadata, index
        it, and harvest its graph neighbourhood.
        """

        if body.arxivId:
            ref = f"arxiv:{body.arxivId.strip()}"
        elif body.doi:
            ref = f"doi:{body.doi.strip().lower()}"
        else:
            raise HTTPException(400, "Enter an arXiv id or a DOI for the paper.")
        try:
            record = semantic_scholar.fetch_paper(ref, fetch=cached_fetch(s))
        except semantic_scholar.SemanticScholarError as exc:
            if exc.status == 404:
                raise HTTPException(
                    404, "We couldn't find that paper. Check the arXiv id or DOI."
                ) from exc
            raise HTTPException(
                502, "Paper lookup is unavailable right now. Try again later."
            ) from exc
        return _add_paper(s, study_id, record, background_tasks, "id")

    def _add_paper(
        s: Session,
        study_id: str,
        record: dict,
        background_tasks: BackgroundTasks,
        source: str,
    ) -> dict:
        """Save a paper at once, and fetch its citations after the answer is sent."""
        known = has_citations(record["paperRef"])
        upsert_paper(s, study_id, record, source=source)
        # Release the write lock before the background session opens its own
        # transaction: on SQLite, no participant's data can be saved while it is held.
        s.commit()
        if known:
            background_tasks.add_task(
                harvest_edges_in_background, study_id, record["paperRef"]
            )
        return {
            "paperRef": record["paperRef"],
            "title": record["title"],
            "edgesPending": known,
        }

    def _identify(extracted: dict) -> dict | None:
        """The paper a PDF holds, only if that paper's title is on its first page."""
        page = f" {_title_key(extracted['firstPage'])} "

        def confirmed(record: dict) -> bool:
            key = _title_key(record["title"])
            return bool(key) and f" {key} " in page

        try:
            with semantic_scholar.budget(semantic_scholar.INTERACTIVE_BUDGET_S):
                for ref in extracted["refs"]:
                    try:
                        record = semantic_scholar.fetch_paper(ref)
                    except semantic_scholar.SemanticScholarError as exc:
                        if exc.status != 404:
                            raise
                        continue
                    if confirmed(record):
                        return record
                for paper in semantic_scholar.search(
                    extracted["title"], limit=3, fields=semantic_scholar.PAPER_FIELDS
                ):
                    record = semantic_scholar.normalize_paper(paper)
                    if confirmed(record):
                        return record
        except semantic_scholar.SemanticScholarError as exc:
            log.info("no Semantic Scholar match for an uploaded PDF: %s", exc)
        return None

    @app.post(
        "/studies/{study_id}/papers/upload",
        dependencies=[deps.study],
    )
    def ingest_paper_pdf(
        study_id: str,
        file: UploadFile,
        background_tasks: BackgroundTasks,
        s: Session = deps.db,
    ) -> dict:
        """
        Ingest a paper from a PDF: extract text + a title guess
        locally, then enrich by DOI/title via S2 when possible.
        """

        content = file.file.read()
        filename = file.filename or "uploaded.pdf"
        if not content.startswith(b"%PDF-"):
            raise HTTPException(415, "Upload a PDF file.")
        extracted = pdf.extract(content)
        if extracted is None:
            raise HTTPException(
                422, "This PDF can’t be opened. It may be damaged or need a password."
            )
        title = extracted["title"] or filename
        record = _identify(extracted)
        if record is None:
            digest = sha256(content).hexdigest()[:16]
            record = {
                "paperRef": f"pdf:{digest}",
                "title": title,
                "authors": [],
                "abstract": "",
            }
        record["fullText"] = extracted["text"]
        return {
            **_add_paper(s, study_id, record, background_tasks, "upload"),
            "textChars": len(extracted["text"]),
        }

    @app.delete(
        "/studies/{study_id}/papers/{paper_ref:path}",
        dependencies=[deps.study],
    )
    def delete_paper(study_id: str, paper_ref: str, s: Session = deps.db) -> dict:

        this_study = {"study_id": study_id}
        paper = s.scalar(select(Paper).filter_by(**this_study, paper_ref=paper_ref))
        if paper is None:
            raise HTTPException(404, f"no paper {paper_ref!r}")
        s.delete(paper)
        s.flush()
        s.execute(delete(PaperLink).filter_by(**this_study, paper_ref=paper_ref))
        # What the study's other papers say about it stays: it is one of the related
        # papers again.
        held = select(Paper.paper_ref).filter_by(**this_study)
        s.execute(
            delete(PaperEdge).where(
                PaperEdge.study_id == study_id,
                or_(
                    PaperEdge.src_ref == paper_ref,
                    and_(
                        PaperEdge.dst_ref == paper_ref, PaperEdge.src_ref.not_in(held)
                    ),
                ),
            )
        )
        return {"deleted": paper_ref}

    @app.get(
        "/studies/{study_id}/papers/found",
        dependencies=[deps.study],
    )
    def find_papers(
        study_id: str,
        q: str = Query(min_length=1, max_length=300),
        s: Session = deps.db,
    ) -> dict:
        """Published studies about ``q`` from the literature library. Where it has few,
        Semantic Scholar is asked first."""
        if asking := literature.look_up(s, q):
            asking.join(_PATIENCE)
            s.commit()  # to see what has joined the library since
        return {
            "library": literature.count(s),
            "papers": literature.find(
                s, q, study_id=study_id, limit=_FOUND, abstract=10_000
            ),
        }

    @app.get(
        "/studies/{study_id}/papers/graph",
        dependencies=[deps.study],
    )
    def papers_graph(study_id: str, s: Session = deps.db) -> dict:
        """
        The study's papers (`ingested`), the papers around them, and how each
        pair is connected.
        """

        ingested = {
            p.paper_ref: p
            for p in s.scalars(select(Paper).where(Paper.study_id == study_id))
        }
        edges = list(s.scalars(select(PaperEdge).where(PaperEdge.study_id == study_id)))
        # An edge can lead to a paper the study does not hold, at either end. The
        # corpus's record describes it best, then what the edge itself says.
        around = {ref for e in edges for ref in (e.src_ref, e.dst_ref)}
        around -= ingested.keys()
        corpus = {
            p.paper_ref: p
            for p in s.scalars(
                select(Paper).where(
                    Paper.paper_ref.in_(around), Paper.study_id == CORPUS_STUDY_ID
                )
            )
        }
        told = {e.dst_ref: e for e in edges if e.dst_title}

        def node(ref: str) -> dict:
            paper = ingested.get(ref) or corpus.get(ref)
            edge = told.get(ref)

            def known(name: str, missing=None):
                value = getattr(paper, name, None)
                if value in (None, "", []):
                    value = getattr(edge, f"dst_{name}", None)
                return missing if value is None else value

            return {
                "paperRef": ref,
                "title": known("title", ""),
                "authors": known("authors", []),
                "year": known("year"),
                "abstract": known("abstract", ""),
                "citationCount": known("citation_count"),
                "ingested": ref in ingested,
            }

        return {
            "studyId": study_id,
            "nodes": [node(ref) for ref in [*ingested, *sorted(around)]],
            "edges": [
                {"src": e.src_ref, "dst": e.dst_ref, "kind": e.kind} for e in edges
            ],
        }

    def _from_library(s: Session, study_id: str, ref: str) -> str | None:
        """Copy a paper of the library into the study. Its title, or None if the library
        does not have it."""
        row = s.scalar(select(Paper).filter_by(study_id=CORPUS_STUDY_ID, paper_ref=ref))
        if row is None:
            return None
        values = {name: getattr(row, name) for name in _LIBRARY_FIELDS}
        _store_paper(s, study_id, ref, values, update={"title": row.title})
        return row.title

    def _warmed_graph_record(s: Session, study_id: str, paper_ref: str) -> dict | None:
        """Build an ingest record from metadata already stored on a graph edge.

        A graph suggestion is not an invitation to make another rate-limited metadata
        request. The edge harvest already paid that cost and stores the preview fields
        needed to make the node useful. This is also the graceful path when Semantic
        Scholar is temporarily returning 429s.
        """
        edge = s.scalar(
            select(PaperEdge)
            .where(
                PaperEdge.study_id == study_id,
                PaperEdge.dst_ref == paper_ref,
                PaperEdge.dst_title != "",
            )
            .order_by(PaperEdge.id.desc())
        )
        if edge is None:
            return None
        kind, _, name = paper_ref.partition(":")
        return {
            "paperRef": paper_ref,
            "title": edge.dst_title,
            "authors": edge.dst_authors or [],
            "year": edge.dst_year,
            "abstract": edge.dst_abstract or "",
            "doi": name if kind == "doi" else "",
            "arxivId": name if kind == "arxiv" else "",
            "url": paper_url(paper_ref),
            "citationCount": edge.dst_citation_count,
        }

    @app.post(
        "/studies/{study_id}/papers/from-graph",
        dependencies=[deps.study],
    )
    def add_paper_from_graph(
        study_id: str,
        body: FromGraphIn,
        background_tasks: BackgroundTasks,
        s: Session = deps.db,
    ) -> dict:
        """Add a paper the researcher sees, in the conversation or around their papers.

        The literature library or the graph already knows it, so adding it works even
        when the remote provider is rate-limited. Only a paper neither knows is
        fetched.
        """
        paper_ref = body.ref.strip()
        if not paper_ref:
            raise HTTPException(400, "Choose a paper first, then try again.")

        existing = s.scalar(
            select(Paper).where(
                Paper.study_id == study_id, Paper.paper_ref == paper_ref
            )
        )
        if existing is not None:
            return {
                "studyId": study_id,
                "paperRef": paper_ref,
                "title": existing.title,
                "edgesPending": False,
            }

        title = _from_library(s, study_id, paper_ref)
        if title is not None:
            touching = or_(
                PaperEdge.src_ref == paper_ref, PaperEdge.dst_ref == paper_ref
            )
            alone = has_citations(paper_ref) and (
                s.scalar(
                    select(PaperEdge.id).where(PaperEdge.study_id == study_id, touching)
                )
                is None
            )
            s.commit()
            if alone:
                background_tasks.add_task(
                    harvest_edges_in_background, study_id, paper_ref
                )
            return {
                "studyId": study_id,
                "paperRef": paper_ref,
                "title": title,
                "edgesPending": alone,
            }

        record = _warmed_graph_record(s, study_id, paper_ref)
        edges_pending = record is None
        if record is None:
            try:
                record = semantic_scholar.fetch_paper(paper_ref, fetch=cached_fetch(s))
            except semantic_scholar.SemanticScholarError as exc:
                raise HTTPException(502, f"Semantic Scholar: {exc}") from exc

        upsert_paper(s, study_id, record, source="graph")
        s.commit()
        # A warm graph node already has the neighbourhood edge that made it
        # actionable. Do not turn a successful click into another rate-limited
        # provider request; only genuinely cold metadata needs enrichment.
        if edges_pending:
            background_tasks.add_task(harvest_edges_in_background, study_id, paper_ref)
        return {
            "studyId": study_id,
            "paperRef": paper_ref,
            "title": record.get("title", paper_ref),
            "edgesPending": edges_pending,
        }

    @app.put(
        "/studies/{study_id}/papers/{paper_ref:path}/links",
        dependencies=[deps.study],
    )
    def set_paper_links(
        study_id: str, paper_ref: str, body: PaperLinksIn, s: Session = deps.db
    ) -> dict:
        """Replace a paper's protocol-element links."""

        for link in s.scalars(
            select(PaperLink).where(
                PaperLink.study_id == study_id, PaperLink.paper_ref == paper_ref
            )
        ):
            s.delete(link)
        s.flush()
        wanted = sorted({t.strip() for t in body.targets if t.strip()})
        for target in wanted:
            s.add(PaperLink(study_id=study_id, paper_ref=paper_ref, target=target))
        return {"paperRef": paper_ref, "links": wanted}

    @app.get("/literature/status")
    def literature_status(s: Session = deps.db) -> dict:
        """How many papers the library has, and how current it is."""
        return literature.status(s)
