import { useLayoutEffect, useRef, type ReactNode } from "react";
import { cn } from "@/lib/cn";
import type { PlanRow } from "@/lib/protocolFormat";

/** What one part says. It lights up once when that changes while it is on the page. */
function PlanValue({ values, open }: Pick<PlanRow, "values" | "open">) {
  const cell = useRef<HTMLElement>(null);
  const text = JSON.stringify(values);
  const shown = useRef(text);
  useLayoutEffect(() => {
    if (shown.current === text) return;
    shown.current = text;
    cell.current?.animate([{ backgroundColor: "var(--accent-wash)" }, { backgroundColor: "transparent" }], { duration: 1600, easing: "ease-out" });
  }, [text]);
  return (
    <dd ref={cell} className="flex min-w-0 flex-col gap-1.5 rounded-control type-body text-text [overflow-wrap:anywhere]">
      {values.map(({ texts, why }, i) => (
        <div key={i} className="flex flex-col gap-0.5">
          {texts.map((line) => <p key={line} dir="auto">{line}</p>)}
          {why !== undefined && <p className="type-note text-text-muted">{why ? `Suggested: ${why}` : "Suggested"}</p>}
        </div>
      ))}
      {values.length === 0 && <p className="type-note text-text-muted">{open}</p>}
    </dd>
  );
}

/** The parts of the plan, each with what it says. Beside the chat every part has its place
 * from the start; `wide` lists only the ones that are settled, for a page of their own. */
export function PlanRows({ rows, wide = false }: { rows: PlanRow[]; wide?: boolean }) {
  return (
    <dl className="min-w-0 divide-y divide-border">
      {rows.filter((row) => !wide || row.values.length).map(({ id, label, values, open }) => (
        <div key={id} className={cn("grid items-baseline gap-x-4 gap-y-1 py-3", wide ? "sm:grid-cols-[10rem_1fr]" : "grid-cols-[7.5rem_1fr]")}>
          <dt className="type-note text-text-muted">{label}</dt>
          <PlanValue values={values} open={open} />
        </div>
      ))}
    </dl>
  );
}

/** The plan beside the chat, with what stands between it and its answer. */
export function PlanPanel({ rows, threats, status, actions }: {
  rows: PlanRow[];
  threats: string[];
  /** Where the plan stands. */
  status: ReactNode;
  /** What can be done with it, the next step last. */
  actions: ReactNode;
}) {
  return (
    <div className="flex h-full min-w-0 flex-col">
      <div className="scroll-region min-h-0 min-w-0 flex-1 overflow-y-auto px-5 py-2" role="region" aria-label="Protocol" tabIndex={0}>
        <PlanRows rows={rows} />
        {threats.length > 0 && (
          <section aria-labelledby="plan-threats" className="border-t border-border py-4">
            <h3 id="plan-threats" className="type-label text-text">Threats to validity</h3>
            <ul className="mt-2 flex flex-col gap-2">
              {threats.map((text) => <li key={text} className="type-note text-text">{text}</li>)}
            </ul>
          </section>
        )}
      </div>
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 border-t border-border px-5 py-3">
        {status}
        <div className="ml-auto flex items-center gap-2">{actions}</div>
      </div>
    </div>
  );
}
