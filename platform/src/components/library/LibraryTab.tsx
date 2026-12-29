import { useEffect, useId, useMemo, useRef, useState } from "react";
import { PageHeader } from "@/components/shell/PageHeader";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { ActionError, Loading, Notice } from "@/components/ui/notice";
import { StableLabel } from "@/components/ui/stable-label";
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Surface } from "@/components/shell/Surface";
import { EmptyState } from "@/components/shell/EmptyState";
import { ItemList } from "@/components/shell/ItemList";
import { SPLIT, SplitView } from "@/components/shell/SplitView";
import { PaperPane } from "./PaperPane";
import { ProtocolLinks } from "./ProtocolLinks";
import { studyApi, type FoundPaper, type GraphNode, type Paper } from "@/lib/studyApi";
import { timeLabel } from "@/lib/dates";
import { announce } from "@/lib/announce";
import { cn } from "@/lib/cn";
import { howStudied, matchesLookup, paperAuthorSummary, paperIdentifier, paperLookupInput } from "@/lib/paperReference";
import { citedPapers, protocolLinkGroups } from "@/lib/protocolTargets";
import { byRelation, connections, relatedPapers, relationLines, type RelatedPaper } from "@/lib/relatedPapers";
import { count } from "@/lib/sessionReview";
import { line } from "@/lib/studySessions";
import { isMissingProtocolError, plainErrorMessage } from "@/lib/uiText";
import { useAsync } from "@/lib/useAsync";

/** Below this many papers a search only gets in the way. */
const SEARCH_FROM = 6;

/** Papers come from a link, a search, a file, or what the protocol cites. */
type Adding = "lookup" | "search" | "upload" | "cited";
type AddState =
  | { kind: "idle" }
  | { kind: "busy"; what: Adding }
  | { kind: "done"; text: string }
  | { kind: "problem"; what: Adding; text: string };

const BUSY: Record<Adding, string> = { lookup: "Looking up the paper…", search: "Searching published studies…", upload: "Reading the PDF…", cited: "Looking up what the protocol cites…" };
const NOT_ADDED: Record<Adding, string> = {
  lookup: "The paper couldn’t be added. Check the link and try again.",
  search: "The search didn’t work. Try again.",
  upload: "The PDF couldn’t be added. Check that it opens, then try again.",
  cited: "Not every paper could be added.",
};

const titleOf = (paper?: { title?: string }) => paper?.title?.trim() || "Untitled paper";

function matches(paper: Paper | GraphNode | FoundPaper, query: string): boolean {
  const said = [paper.title, ...(paper.authors ?? []), paper.year, paperIdentifier(paper), "venue" in paper && paper.venue].join(" ").toLowerCase();
  return query.toLowerCase().split(/\s+/).every((word) => said.includes(word));
}

/* Literature: the study's papers and the work around them in one list, and the
 * chosen paper beside it. */
export function LibraryTab({
  studyId,
  active = true,
  hasProtocol,
}: {
  studyId: string;
  /** Whether this section is on screen; it stays mounted while it is not. */
  active?: boolean;
  /** Whether the study has an applied protocol to link papers to. */
  hasProtocol: boolean;
}) {
  const paperRequest = useAsync(() => studyApi.papers(studyId), [studyId]);
  const graphRequest = useAsync(() => studyApi.papersGraph(studyId), [studyId]);
  const protocolRequest = useAsync(
    () =>
      hasProtocol
        ? studyApi.protocol(studyId).catch((error: unknown) => {
            if (isMissingProtocolError(error)) return null;
            throw error;
          })
        : Promise.resolve(null),
    [studyId, hasProtocol],
  );
  const graph = graphRequest.data;
  const papers = useMemo(
    () => [...(paperRequest.data ?? [])].sort((a, b) => b.addedAt.localeCompare(a.addedAt) || titleOf(a).localeCompare(titleOf(b))),
    [paperRequest.data],
  );
  const related = useMemo(() => (graph ? relatedPapers(graph) : []), [graph]);

  const [scope, setScope] = useState<"study" | "related" | "found">("study");
  /** What the last search found. It takes the place of the lists until it is closed. */
  const [found, setFound] = useState<FoundPaper[]>([]);
  const [chosen, setChosen] = useState<string | null>(null);
  /** On a phone the list and the paper take turns. */
  const [reading, setReading] = useState(false);
  const [lookup, setLookup] = useState("");
  const [addState, setAddState] = useState<AddState>({ kind: "idle" });
  const [pendingPaper, setPendingPaper] = useState<string | null>(null);
  const [joining, setJoining] = useState(false);
  const [joinError, setJoinError] = useState<string | null>(null);
  const [removeOpen, setRemoveOpen] = useState(false);
  const [removing, setRemoving] = useState(false);
  const [removeError, setRemoveError] = useState<string | null>(null);

  const pdfInput = useRef<HTMLInputElement>(null);
  const page = useRef<HTMLDivElement>(null);
  const keepRef = useRef<HTMLButtonElement>(null);
  const lookupId = useId();

  const listed: { label: string; headed?: boolean; items: Listed[] }[] =
    scope === "study" ? [{ label: "Study papers", items: papers }] : scope === "found" ? [{ label: "Found papers", items: found }] : byRelation(related);
  const opened = chosen ?? listed.flatMap((group) => group.items)[0]?.paperRef;
  const added = papers.find((paper) => paper.paperRef === opened);
  const suggested = added ? undefined : [...found, ...related].find((paper) => paper.paperRef === opened);
  const own = suggested ? undefined : (added ?? papers[0]);
  const open = own ?? suggested;
  const protocolState = protocolRequest.data ? "ready" : protocolRequest.error ? "error" : protocolRequest.loading ? "loading" : "none";
  const linkGroups = protocolLinkGroups(protocolRequest.data);

  /* Back on screen: refresh quietly, keeping what is shown. */
  const wasActive = useRef(active);
  useEffect(() => {
    if (active && !wasActive.current) {
      paperRequest.reload();
      graphRequest.reload();
      protocolRequest.reload();
    }
    wasActive.current = active;
  }, [active, paperRequest.reload, graphRequest.reload, protocolRequest.reload]);

  /* Related work arrives a moment after a paper is added: look again a few
   * times while the section is on screen. */
  useEffect(() => {
    if (pendingPaper && graph?.edges.some((edge) => edge.src === pendingPaper || edge.dst === pendingPaper)) setPendingPaper(null);
  }, [pendingPaper, graph]);
  useEffect(() => {
    if (!pendingPaper || !active) return;
    let timer: number;
    let attempts = 0;
    const poll = () => {
      graphRequest.reload();
      if (++attempts < 6) timer = window.setTimeout(poll, 1000);
      else setPendingPaper(null);
    };
    timer = window.setTimeout(poll, 1000);
    return () => window.clearTimeout(timer);
  }, [pendingPaper, active, graphRequest.reload]);

  /** The other list starts at its first paper. */
  function show(next: typeof scope) {
    setScope(next);
    setChosen(null);
    setJoinError(null);
  }

  function choose(ref: string) {
    setJoinError(null);
    setChosen(ref);
  }

  /** The papers changed on the server: list them as they are now, then open one. */
  async function refresh(ref?: string) {
    const [now, around] = await Promise.all([studyApi.papers(studyId), studyApi.papersGraph(studyId)].map((load) => load.catch(() => null)));
    if (now) paperRequest.setData(now as Paper[]);
    else paperRequest.reload();
    if (around) graphRequest.setData(around as typeof graph);
    else graphRequest.reload();
    setChosen(ref ?? null);
  }

  async function add(what: Adding, send: () => Promise<{ paperRef: string; title?: string; edgesPending?: boolean }>, name?: string) {
    if (addState.kind === "busy") return;
    setAddState({ kind: "busy", what });
    try {
      const result = await send();
      const title = name ?? titleOf(result);
      const text = papers.some((paper) => paper.paperRef === result.paperRef)
        ? `“${title}” is already in this study.`
        : `Added ${what === "cited" && cited.length > 1 ? count(cited.length, "paper") : `“${title}”`}.`;
      await refresh(result.paperRef);
      setScope("study");
      setReading(true);
      if (what === "lookup") setLookup("");
      if (result.edgesPending) setPendingPaper(result.paperRef);
      setAddState({ kind: "done", text });
    } catch (error) {
      setAddState({ kind: "problem", what, text: plainErrorMessage(error, NOT_ADDED[what]) });
      if (what === "cited") paperRequest.reload(); // Those before the failure are here.
    }
  }

  function addPaper() {
    if (!lookup.trim()) return;
    const typed = paperLookupInput(lookup);
    if ("problem" in typed) return setAddState({ kind: "problem", what: "lookup", text: typed.problem });
    if ("words" in typed) return void search(typed.words);
    const existing = papers.find((paper) => matchesLookup(paper, typed));
    void add("lookup", async () => existing ?? studyApi.ingestPaper(studyId, typed));
  }

  async function search(words: string) {
    if (addState.kind === "busy") return;
    setAddState({ kind: "busy", what: "search" });
    try {
      const { library, papers: now } = await studyApi.findPapers(studyId, words);
      setAddState(now.length ? { kind: "idle" } : { kind: "done", text: library ? "No published study found. Try other words, or paste a link." : "StudyLoop’s library is still empty. Settings says why. A link or a PDF works already." });
      if (!now.length) return;
      setFound(now);
      show("found");
      setReading(false);
      announce(`${count(now.length, "paper")} found`);
    } catch (error) {
      setAddState({ kind: "problem", what: "search", text: plainErrorMessage(error, NOT_ADDED.search) });
    }
  }

  async function join(paper: { paperRef: string; title?: string }) {
    if (joining) return;
    setJoining(true);
    setJoinError(null);
    try {
      const result = await studyApi.addPaperFromGraph(studyId, paper.paperRef);
      await refresh(result.paperRef);
      if (result.edgesPending) setPendingPaper(result.paperRef);
      announce(`Added “${titleOf(paper)}” to this study.`);
    } catch (error) {
      setJoinError(plainErrorMessage(error, "The paper couldn’t be added. Try again."));
    } finally {
      setJoining(false);
    }
  }

  async function removePaper(paper: Paper) {
    if (removing) return;
    const index = papers.indexOf(paper);
    setRemoving(true);
    setRemoveError(null);
    try {
      await studyApi.deletePaper(studyId, paper.paperRef);
      await refresh((papers[index + 1] ?? papers[index - 1])?.paperRef);
      setScope("study");
      setReading(false);
      setRemoveOpen(false);
      announce(`“${titleOf(paper)}” removed from this study.`);
    } catch (error) {
      setRemoveError(plainErrorMessage(error, "The paper couldn’t be removed. Try again."));
    } finally {
      setRemoving(false);
    }
  }

  /* The papers a template or a chat put in the protocol, once they are here too. */
  const listedRefs = new Set(papers.map((paper) => paper.paperRef.toLowerCase()));
  const cited = paperRequest.data ? citedPapers(protocolRequest.data).filter((ref) => !listedRefs.has(ref.toLowerCase())) : [];
  const one = cited.length === 1;
  const addCited = () =>
    void add("cited", async () => {
      const [first, ...rest] = cited;
      for (const ref of rest) await studyApi.addPaperFromGraph(studyId, ref);
      return studyApi.addPaperFromGraph(studyId, first);
    });

  const adding = addState.kind === "busy" ? addState.what : null;
  const words = !lookup.trim() || "words" in paperLookupInput(lookup);
  const stale = scope === "related" ? graphRequest : paperRequest;

  return (
    <Surface label="Literature">
      <form
        noValidate
        onSubmit={(event) => {
          event.preventDefault();
          addPaper();
        }}
        className={cn("flex flex-col gap-1", reading && "max-md:hidden")}
      >
        <PageHeader
          title="Literature"
          actions={
            <>
              <input
                ref={pdfInput}
                type="file"
                accept="application/pdf"
                className="sr-only"
                tabIndex={-1}
                aria-label="Upload a PDF"
                onChange={(event) => {
                  const file = event.target.files?.[0];
                  if (file) void add("upload", () => studyApi.uploadPaperPdf(studyId, file), file.name);
                  event.target.value = "";
                }}
              />
              <Input
                aria-label="Search words, link, DOI or arXiv ID"
                value={lookup}
                maxLength={2048}
                readOnly={Boolean(adding)}
                autoComplete="off"
                spellCheck={false}
                aria-invalid={(addState.kind === "problem" && addState.what === "lookup") || undefined}
                aria-describedby={lookupId}
                onChange={(event) => {
                  setLookup(event.target.value);
                  setAddState({ kind: "idle" });
                }}
                placeholder="Search words, link, DOI or arXiv ID"
                className="w-full sm:w-80"
              />
              <Button type="button" variant="secondary" busy={adding === "upload"} onClick={() => !adding && pdfInput.current?.click()}>
                Upload PDF
              </Button>
              {/* Beside a paper that can join the study, that is the next step. */}
              <Button type="submit" variant={suggested ? "secondary" : "default"} busy={adding === "lookup" || adding === "search"} aria-disabled={(!lookup.trim() && !adding) || undefined}>
                <StableLabel widest="Add paper">{words ? "Search" : "Add paper"}</StableLabel>
              </Button>
            </>
          }
        />
        {/* One line kept free, so a message never moves the papers below. */}
        <p
          id={lookupId}
          role={addState.kind === "problem" ? "alert" : "status"}
          className={cn("min-h-[1lh] type-body sm:text-right", addState.kind === "problem" ? "text-critical" : "text-text-muted")}
        >
          {addState.kind === "busy" ? BUSY[addState.what] : addState.kind !== "idle" && addState.text}
          {cited.length > 0 && (addState.kind === "idle" || (addState.kind === "problem" && addState.what === "cited")) && (
            <>
              {addState.kind === "idle" && `The protocol cites ${count(cited.length, "paper")} that ${one ? "isn’t" : "aren’t"} here.`}{" "}
              <button type="button" className="link" onClick={addCited}>
                {addState.kind === "idle" ? `Add ${one ? "it" : "them"}` : "Try again"}
              </button>
            </>
          )}
        </p>
      </form>

      <div ref={page} className="contents">
        {!paperRequest.data ? (
          paperRequest.error ? (
            <Notice kind="problem" onRetry={paperRequest.reload}>
              This study’s papers couldn’t be loaded. {paperRequest.error}
            </Notice>
          ) : (
            /* The list's own frame, so the page doesn't jump when the papers arrive. */
            <div className={SPLIT}>
              <Loading className="px-5 py-4">Loading papers…</Loading>
            </div>
          )
        ) : !open ? (
          <div className="sheet grid md:h-[var(--split-h)]">
            <EmptyState
              className="justify-center"
              title="No papers yet"
              headingLevel={3}
              line="Search published studies by words, paste a paper’s link, or upload its PDF. Related work appears once a paper is here."
            />
          </div>
        ) : (
          <SplitView
            listName="Papers"
            reading={reading}
            onBack={() => setReading(false)}
            list={
              <>
                <div className="flex shrink-0 flex-col gap-3 px-4 pt-4">
                  {scope === "found" ? (
                    /* As high as the control it stands for, so the list stays where it is. */
                    <div className="flex h-9 items-center justify-between gap-3">
                      {/* Its licence asks to be named where its data is shown. */}
                      <p className="min-w-0 type-note text-text-muted">
                        {count(found.length, "paper")} from{" "}
                        <a className="link" href="https://www.semanticscholar.org" target="_blank" rel="noreferrer">Semantic Scholar</a>
                      </p>
                      <Button type="button" variant="plain" size="sm" className="-mr-3" aria-label="Close the search" onClick={() => show("study")}>
                        Close
                      </Button>
                    </div>
                  ) : (
                    <SegmentedControl
                      aria-label="Papers"
                      value={scope}
                      onChange={show}
                      options={[
                        { value: "study", label: `In study (${papers.length})` },
                        { value: "related", label: `Related (${related.length})` },
                      ]}
                      className="grid grid-cols-2"
                    />
                  )}
                  {stale.error && (
                    <Notice kind="offline" onRetry={stale.reload}>
                      The papers couldn’t be refreshed.{stale.updatedAt ? ` Last updated ${timeLabel(stale.updatedAt)}.` : ""}
                    </Notice>
                  )}
                </div>
                <ItemList<Listed>
                  key={scope}
                  groups={listed}
                  noun="paper"
                  keyOf={(paper) => paper.paperRef}
                  matches={matches}
                  searchable={scope !== "found" && papers.length + related.length >= SEARCH_FROM}
                  selected={open.paperRef}
                  onSelect={(paper) => {
                    choose(paper.paperRef);
                    setReading(true);
                  }}
                  onFound={(paper) => choose(paper.paperRef)}
                  none={pendingPaper || graphRequest.loading ? "Finding related papers…" : "No related papers found."}
                >
                  {(paper) => <PaperRow paper={paper} here={scope === "found" && listedRefs.has(paper.paperRef.toLowerCase())} />}
                </ItemList>
              </>
            }
          >
            <PaperPane
              key={open.paperRef}
              paper={open}
              relations={suggested && ("relations" in suggested ? relationLines(suggested) : [howStudied(suggested)].filter(Boolean))}
              footer={suggested ? (
                <>
                  <ActionError>{joinError}</ActionError>
                  <Button size="sm" busy={joining} onClick={() => void join(suggested)}>Add to study</Button>
                </>
              ) : (
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() => {
                    setRemoveError(null);
                    setRemoveOpen(true);
                  }}
                >
                  Remove paper
                </Button>
              )}
            >
              {own && (
                <div className="mt-6 empty:hidden">
                  <ProtocolLinks
                    studyId={studyId}
                    paper={own}
                    groups={linkGroups}
                    protocol={protocolState}
                    onSaved={(links) =>
                      paperRequest.setData((current) => current?.map((paper) => (paper.paperRef === own.paperRef ? { ...paper, links } : paper)) ?? null)
                    }
                    onRetryProtocol={protocolRequest.reload}
                  />
                </div>
              )}
            </PaperPane>
          </SplitView>
        )}
      </div>

      <Dialog open={removeOpen} onOpenChange={(next) => !removing && setRemoveOpen(next)}>
        <DialogContent
          initialFocus={keepRef}
          /* The paper and its button are gone: carry on from the next paper. */
          fallbackFocus={() => page.current?.querySelector<HTMLElement>("[aria-current]") ?? null}
        >
          <DialogHeader>
            <DialogTitle>Remove this paper?</DialogTitle>
          </DialogHeader>
          <DialogBody>
            <DialogDescription>
              “<bdi>{titleOf(open)}</bdi>” and its protocol links will be removed from this study. You can add it again
              later.
            </DialogDescription>
          </DialogBody>
          <DialogFooter error={removeError}>
            <Button ref={keepRef} variant="secondary" onClick={() => !removing && setRemoveOpen(false)}>
              Cancel
            </Button>
            <Button variant="danger" busy={removing} onClick={() => own && void removePaper(own)}>
              Remove from study
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </Surface>
  );
}

type Listed = Paper | RelatedPaper | FoundPaper;

function PaperRow({ paper, here }: { paper: Listed; /** A search found what the study has already. */ here: boolean }) {
  const own = "addedAt" in paper ? paper : undefined;
  const tie = here ? "In this study"
    : "addedAt" in paper ? paper.links.length > 0 && count(paper.links.length, "protocol link")
    : "relations" in paper ? connections(paper) > 1 && `Connected to ${connections(paper)} of your papers`
    : howStudied(paper);
  return (
    <>
      <span dir="auto" className="line-clamp-3 type-body font-medium text-text">{titleOf(paper)}</span>
      <span className="block truncate type-caption text-text-muted">
        {line(
          paperAuthorSummary(paper.authors),
          paper.year ? String(paper.year) : undefined,
          !own && paper.citationCount != null && count(paper.citationCount, "citation"),
        ) || (own?.hasFullText ? "Uploaded PDF" : "No author or year recorded")}
      </span>
      {tie && <span className="block truncate type-caption text-text-muted">{tie}</span>}
    </>
  );
}
