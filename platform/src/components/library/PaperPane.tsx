import type { ReactNode } from "react";
import { ExternalLink } from "lucide-react";
import { paperAuthorSummary, paperIdentifier, paperSourceHref, readableAbstract } from "@/lib/paperReference";
import { count } from "@/lib/sessionReview";
import type { FoundPaper, GraphNode, Paper } from "@/lib/studyApi";
import { line } from "@/lib/studySessions";
import { inWords } from "@/lib/uiText";

/* A paper: what it is, its abstract, and what can be done with it. */
export function PaperPane({
  paper,
  relations = [],
  children,
  footer,
}: {
  paper: Paper | GraphNode | FoundPaper;
  /** How a paper is connected to the study's, or who took part in it, a line for each. */
  relations?: string[];
  children?: ReactNode;
  footer?: ReactNode;
}) {
  const own = "doi" in paper ? paper : undefined;
  const { authors = [], year, citationCount } = paper;
  const source = paperSourceHref(paper);
  const identifier = paperIdentifier(paper) ?? (source ? new URL(source).hostname : own?.hasFullText ? "Uploaded PDF" : "");
  return (
    <section aria-label="Paper details" className="flex min-h-0 min-w-0 flex-1 flex-col">
      <div role="region" aria-label="About this paper" tabIndex={0} className="scroll-region min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 py-5 sm:px-6 short:overflow-visible">
        <h3 tabIndex={-1} dir="auto" className="type-section break-words text-text">{paper.title || "Untitled paper"}</h3>
        <p className="mt-1 type-body text-text-muted">
          {/* Up to six names fit; beyond that the first stands for all, and the paper has the rest. */}
          {line(authors.length > 6 ? paperAuthorSummary(authors) : inWords(authors), year ? String(year) : undefined, "venue" in paper ? paper.venue : undefined) || "No author or year recorded"}
        </p>
        <p className="flex flex-wrap items-center gap-x-3 type-body text-text-muted">
          {source ? (
            <a href={source} target="_blank" rel="noreferrer" className="link inline-flex items-center gap-1">
              {identifier}
              <ExternalLink className="size-3.5" aria-label="(opens in a new tab)" />
            </a>
          ) : identifier}
          {citationCount != null && <span className="tabular">{count(citationCount, "citation")}</span>}
        </p>
        {relations.map((relation) => <p key={relation} className="mt-3 max-w-reading type-body text-text">{relation}</p>)}
        {paper.abstract && (
          <>
            <h4 className="mt-5 type-label text-text">Abstract</h4>
            <p dir="auto" className="mt-2 max-w-reading whitespace-pre-line break-words type-body text-text">{readableAbstract(paper.abstract)}</p>
          </>
        )}
        {children}
      </div>
      {footer && <div className="flex shrink-0 flex-wrap items-center justify-end gap-x-4 gap-y-2 border-t border-border px-4 py-3 sm:px-6">{footer}</div>}
    </section>
  );
}
