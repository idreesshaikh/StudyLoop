import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { CircleAlert } from "lucide-react";
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import type { CompileResult } from "@/lib/conversationApi";
import { studyApi } from "@/lib/studyApi";
import { Section } from "./Section";
import { SectionIndex } from "./SectionIndex";
import { StableLabel } from "@/components/ui/stable-label";
import { inWords, isMissingProtocolError, upperFirst } from "@/lib/uiText";
import {
  missingTranslations,
  otherSettings,
  protocolChanges,
  protocolPlaceholders,
  reviewSections,
  type Placeholder,
  type ReviewSection,
} from "@/lib/protocolFormat";

/** What is still open in the draft, each with the field that settles it. */
function Open({ items, onEdit }: { items: Placeholder[]; onEdit?: (field?: string) => void }) {
  return (
    <ul className="mt-2 flex flex-col gap-1">
      {items.map(({ field, message }) => (
        <li key={message} className="flex flex-wrap items-center justify-between gap-x-3 type-body text-text">
          <span className="min-w-0 flex-1 basis-56">{message}</span>
          {onEdit && (
            <Button type="button" variant="plain" size="sm" className="-mr-3 ml-auto" aria-label={`Fix: ${message}`} onClick={() => onEdit(field)}>
              Fix
            </Button>
          )}
        </li>
      ))}
    </ul>
  );
}

/* What applying this draft would do: the protocol in plain words, in the order
 * of the form, with what changed first when a protocol is already applied. */
export function FinishReview({
  open,
  onOpenChange,
  compile,
  compiling,
  applying,
  applyError,
  applied,
  onApply,
  studyId,
  onEdit,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  compile: CompileResult | null;
  compiling: boolean;
  applying: boolean;
  applyError: string | null;
  applied: boolean;
  onApply: () => void;
  /** Lets the review compare the draft with the protocol already applied. */
  studyId?: string;
  /** Opens the protocol form, at a field when one is named. */
  onEdit?: (field?: string) => void;
}) {
  /* The applied protocol: undefined while unknown, null when none is applied. */
  const [appliedDoc, setAppliedDoc] = useState<Record<string, unknown> | null | undefined>(undefined);
  const { id: routeStudy } = useParams();
  const study = studyId ?? routeStudy;
  const planLink = useRef<HTMLAnchorElement>(null);

  useEffect(() => {
    if (!open || !study) return;
    let current = true;
    setAppliedDoc(undefined);
    studyApi
      .protocol(study)
      .then((doc) => current && setAppliedDoc(doc ?? null))
      .catch((e) => current && setAppliedDoc(isMissingProtocolError(e) ? null : undefined));
    return () => {
      current = false;
    };
  }, [open, study]);

  /* After applying, the next step takes the focus the Apply button had. */
  useEffect(() => {
    if (applied) planLink.current?.focus();
  }, [applied]);

  const draft = compile?.protocol;
  const placeholders = draft ? protocolPlaceholders(draft, compile?.unwritten) : [];
  const untranslated = draft ? missingTranslations(draft) : [];
  const changes = draft && appliedDoc ? protocolChanges(appliedDoc, draft) : null;
  const valid = compile?.valid ?? false;
  const warnings = compile?.warnings ?? [];
  /* Where this draft stands. "Up to date" only when the applied protocol says
   * the same thing; a new edit always reads as changed. */
  const upToDate = !applied && changes !== null && changes.length === 0;
  const status = applied
    ? "Participants you add from now on use this version."
    : appliedDoc === undefined || (appliedDoc !== null && !draft)
      ? null
      : appliedDoc === null
        ? "Not applied yet."
        : upToDate
          ? "Applied. Nothing has changed since."
          : "Changed since it was applied. Apply again to use the changes.";
  const blocked = placeholders.length > 0 || !valid || compiling;

  const sections: (ReviewSection & { note?: string })[] = draft
    ? [
        {
          id: "changes",
          heading: "What changes",
          note: "Participants you already added keep the version they were added with.",
          items: (changes ?? []).map((text) => ({ text })),
        },
        { id: "threats", heading: "Threats to validity", items: (compile?.threats ?? []).map((text) => ({ text })) },
        ...reviewSections(draft),
        {
          id: "other",
          heading: "Other settings",
          note: "Set by StudyLoop or the template. The analysis follows your design and measures.",
          items: [...(warnings.length ? [{ label: "Notes", text: warnings.map(upperFirst).join("\n") }] : []), ...otherSettings(draft)],
        },
      ].filter((section) => section.items.length > 0)
    : [];
  const index = sections.map(({ id, heading }) => ({ id: `review-h-${id}`, label: heading }));

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="dialog--form">
        <DialogHeader>
          <DialogTitle>{applied ? "Protocol applied" : "Review protocol"}</DialogTitle>
          <DialogDescription>
            {status ?? "What will be applied, in plain words."}
          </DialogDescription>
        </DialogHeader>
        <DialogBody className="form-body">
          <SectionIndex sections={draft ? index : []} />
          <div className="flex min-w-0 flex-col gap-section">
            {placeholders.length > 0 && (
              <div className="rounded-plate bg-critical-wash px-4 py-3" role="group" aria-labelledby="review-placeholders">
                <p id="review-placeholders" className="flex items-center gap-2 type-label text-critical">
                  <CircleAlert className="size-4 shrink-0" aria-hidden />
                  {placeholders.length === 1 ? "1 thing" : `${placeholders.length} things`} to fill in{upToDate ? "" : " before applying"}
                </p>
                <Open items={placeholders} onEdit={onEdit} />
                {!onEdit && <p className="mt-2 type-note text-text-muted">Fill them in with Edit details, beside the draft.</p>}
              </div>
            )}

            {untranslated.length > 0 && (
              <div className="rounded-plate bg-surface px-4 py-3" role="group" aria-labelledby="review-untranslated">
                <p id="review-untranslated" className="type-label text-text">
                  Not translated yet
                </p>
                <p className="mt-1 type-note text-text-muted">What is missing is shown in the language it was written in.</p>
                <Open items={untranslated} onEdit={onEdit} />
              </div>
            )}

            {compile && !valid && (compile.errors.length > 0 || compile.unresolved.length > 0) && (
              <div className="rounded-plate bg-critical-wash px-4 py-3" role="group" aria-labelledby="review-invalid">
                <p id="review-invalid" className="flex items-center gap-2 type-label text-critical">
                  <CircleAlert className="size-4 shrink-0" aria-hidden />
                  This draft can’t be applied yet
                </p>
                <ul className="mt-2 flex list-disc flex-col gap-1 pl-6 type-body text-text">
                  {compile.errors.map((e, i) => (
                    <li key={i} className="[overflow-wrap:anywhere]">
                      {upperFirst(e)}
                    </li>
                  ))}
                  {compile.unresolved.length > 0 && (
                    <li>
                      Still to decide: {inWords(compile.unresolved)}.
                    </li>
                  )}
                </ul>
              </div>
            )}

            {sections.map((section) => (
              <Section key={section.id} {...section} id={`review-h-${section.id}`} />
            ))}
            {!draft && (
              <p className="type-body text-text-muted">
                {compiling ? "Checking the draft…" : "The draft couldn’t be checked. Close this review and open it again."}
              </p>
            )}
          </div>
        </DialogBody>
        <DialogFooter error={applyError}>
          {onEdit ? (
            <Button type="button" variant="secondary" aria-disabled={applying || undefined} onClick={() => onEdit()}>
              Edit details
            </Button>
          ) : (
            <Button type="button" variant="secondary" aria-disabled={applying || undefined} onClick={() => onOpenChange(false)}>
              Keep editing
            </Button>
          )}
          {applied || upToDate ? (
            <Button asChild>
              <Link ref={planLink} to="?tab=plan" onClick={() => onOpenChange(false)}>
                Plan recruitment
              </Link>
            </Button>
          ) : (
            <Button
              type="button"
              onClick={onApply}
              busy={applying}
              aria-disabled={!applying && blocked ? true : undefined}
              aria-describedby={placeholders.length ? "review-placeholders" : undefined}
            >
              <StableLabel widest="Plan recruitment">Apply protocol</StableLabel>
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
