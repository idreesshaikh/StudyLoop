import type { ReactNode } from "react";

/* A page: one scroller the keyboard can reach, with the content centred in it. In a short window
 * the page scrolls as one instead. `relative` keeps visually hidden nodes inside the scroller. */
export function Surface({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div
      className="relative h-full min-h-0 overflow-auto overscroll-contain short:h-auto short:overflow-visible"
      tabIndex={0}
      role="region"
      aria-label={label}
    >
      <div className="mx-auto flex w-full max-w-work flex-col gap-section p-gutter">{children}</div>
    </div>
  );
}
