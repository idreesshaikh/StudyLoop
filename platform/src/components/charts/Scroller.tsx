import type { ReactNode } from "react";

/* A wide table that scrolls sideways on a narrow screen. It takes the
 * keyboard focus, so arrow keys can scroll it, and is named for that stop. */
export function Scroller({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div role="region" aria-label={label} tabIndex={0} className="w-full overflow-x-auto rounded-control">
      {children}
    </div>
  );
}
