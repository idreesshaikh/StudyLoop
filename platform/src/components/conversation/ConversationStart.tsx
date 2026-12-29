import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { PageHeader } from "@/components/shell/PageHeader";
import type { PlanRow } from "@/lib/protocolFormat";
import { PlanRows } from "./PlanPanel";

/* Example openings: each is a question a researcher might bring, not a
 * finished brief, so the assistant's first reply shows the conversation. */
const OPENINGS = [
  ["Two websites", "Do people find what they need faster on our new website than on the old one?"],
  ["Reading", "Do people read a text differently when it has pictures beside it?"],
  ["Debugging time", "Compare how long debugging takes with and without an AI assistant."],
] as const;

/* The first view of a study with nothing in it yet. With an assistant, it is
 * one question and a text box. Without one, the form leads, so the first step
 * is never a message that cannot be answered. */
export function ConversationStart({
  onUse,
  onEnterDetails,
  composer,
  notice,
  assistantAvailable = true,
  studyPath,
}: {
  onUse: (text: string) => void;
  onEnterDetails?: () => void;
  composer: ReactNode;
  /** Why the last message got no reply. */
  notice?: ReactNode;
  assistantAvailable?: boolean;
  /** Where Settings leads back to. */
  studyPath: string;
}) {
  if (!assistantAvailable) {
    return (
      <section aria-labelledby="study-start-heading" className="mx-auto max-w-narrow text-center">
        <h2 id="study-start-heading" tabIndex={-1} className="type-title text-text">Set up your study</h2>
        <p className="mt-3 type-body text-text-muted">
          Connect a language model to plan it in a conversation, or fill in the protocol yourself.
        </p>
        <div className="mt-6 flex flex-wrap justify-center gap-3">
          {onEnterDetails && <Button variant="secondary" onClick={onEnterDetails}>Enter protocol details</Button>}
          <Button asChild><Link to="/settings" state={{ from: studyPath }}>Connect a model</Link></Button>
        </div>
        <p className="mt-6 type-note text-text-muted">
          Or start from a <Link className="link" to="/repertoire">template</Link>.
        </p>
      </section>
    );
  }
  return (
    <section aria-labelledby="study-start-heading" className="relative max-w-reading">
      <h2 id="study-start-heading" tabIndex={-1} className="type-title text-center text-text">What would you like to study?</h2>
      <div className="mt-6">{composer}</div>
      <div className="mt-3 flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 type-note">
        <details className="text-text-muted" data-example-questions>
          <summary className="cursor-pointer rounded-control py-2 hover:text-text">Example questions</summary>
          <ul className="flex flex-wrap gap-x-4">
            {OPENINGS.map(([label, text]) => (
              <li key={label}>
                <button type="button" className="rounded-control py-2 text-accent hover:underline" onClick={(event) => {
                  event.currentTarget.closest("details")?.removeAttribute("open");
                  onUse(text);
                }}>{label}</button>
              </li>
            ))}
          </ul>
        </details>
        {onEnterDetails && (
          <button type="button" className="link py-2" onClick={onEnterDetails}>
            Enter protocol details
          </button>
        )}
      </div>
      {/* Below everything and outside the flow, so it moves nothing. */}
      {notice && <div className="absolute inset-x-0 top-full pt-4">{notice}</div>}
    </section>
  );
}

/* A study with a protocol nobody has talked about yet: from a template, from
 * the form, or applied. It shows what the study is, with the one next step. */
export function ProtocolStart({
  rows,
  title,
  status,
  actions,
  composer,
}: {
  rows: PlanRow[];
  /** The protocol's own title, when the study has another. */
  title?: string;
  /** Where the draft stands, and what can be done with it, the next step last. */
  status?: ReactNode;
  actions?: ReactNode;
  composer: ReactNode;
}) {
  return (
    <section aria-labelledby="study-start-heading" className="flex flex-col gap-6">
      <PageHeader id="study-start-heading" title="Protocol" note={status ?? ""} actions={actions} className="mb-2" />

      <div className="sheet px-4 sm:px-5">
        {title && (
          <p dir="auto" className="border-b border-border py-4 type-subhead text-text [overflow-wrap:anywhere]">{title}</p>
        )}
        <PlanRows rows={rows} wide />
      </div>

      <div className="flex flex-col gap-2 empty:hidden">{composer}</div>
    </section>
  );
}
