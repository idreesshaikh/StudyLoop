import { ExternalLink } from "lucide-react";
import { EmptyState } from "@/components/shell/EmptyState";
import { Button } from "@/components/ui/button";
import { StableLabel } from "@/components/ui/stable-label";
import { howStudied, paperAuthorSummary, paperSourceHref, readableAbstract } from "@/lib/paperReference";
import { line } from "@/lib/studySessions";
import type { SimilarStudy } from "@/lib/types";

/** Published studies like the one being planned: who took part, how, and where to read it. */
export function SimilarStudies({ studies, added, onAdd, onCompare }: {
  studies: SimilarStudy[];
  added: ReadonlySet<string>;
  onAdd?: (ref: string) => void;
  onCompare: () => void;
}) {
  return (
    <div className="flex h-full min-h-0 min-w-0 flex-col">
      <div className="scroll-region min-h-0 flex-1 divide-y divide-border overflow-y-auto px-5" role="region" aria-label="Similar studies" tabIndex={0}>
        {studies.length === 0 && <EmptyState line="Published studies like yours appear here once you have said what you want to find out." />}
        {studies.map((study) => {
          const href = paperSourceHref({ paperRef: study.identifier ?? "" });
          const inStudy = study.inStudy || added.has(study.ref);
          const how = howStudied(study);
          return (
            <article key={study.ref} className="flex flex-col gap-1.5 py-4" aria-labelledby={`similar-${study.ref}`}>
              <h4 id={`similar-${study.ref}`} dir="auto" className="type-label text-text [overflow-wrap:anywhere]">{study.title}</h4>
              <p className="type-note text-text-muted [overflow-wrap:anywhere]">{line(paperAuthorSummary(study.authors), study.venue, study.year ? String(study.year) : undefined)}</p>
              {how && <p className="type-body text-text">{how}</p>}
              {study.abstract && <p dir="auto" className="line-clamp-3 type-note text-text-muted">{readableAbstract(study.abstract)}</p>}
              <div className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-2">
                {onAdd && (
                  /* One button that becomes its own result, so focus stays on it. */
                  <Button size="sm" variant={inStudy ? "ghost" : "secondary"} aria-disabled={inStudy || undefined} onClick={() => onAdd(study.ref)}>
                    <StableLabel widest="Add to study">{inStudy ? "In this study" : "Add to study"}</StableLabel>
                  </Button>
                )}
                {href && (
                  <a className="link inline-flex items-center gap-1 type-note" href={href} target="_blank" rel="noreferrer">
                    Open paper
                    <ExternalLink className="size-3.5" aria-label="(opens in a new tab)" />
                  </a>
                )}
              </div>
            </article>
          );
        })}
      </div>
      <div className="flex items-center justify-between gap-x-4 border-t border-border px-5 py-3">
        {/* Its licence asks to be named where its data is shown. */}
        <a className="link type-note" href="https://www.semanticscholar.org" target="_blank" rel="noreferrer">
          Papers from Semantic Scholar
        </a>
        <Button size="sm" variant="secondary" onClick={onCompare}>Compare methods…</Button>
      </div>
    </div>
  );
}
