import type { ReactNode, Ref } from "react";
import { cn } from "@/lib/cn";

/* The top of every page, drawn once: what the page has to say, a line under it
 * if one is needed, and what to do on the title's own line. A page whose line
 * comes and goes gives an empty one, which keeps its place. */
export function PageHeader({
  title,
  level = 2,
  id,
  headingRef,
  note,
  actions,
  className,
}: {
  title: ReactNode;
  /** 1 on a page of its own, 2 inside a study, whose name is the h1. */
  level?: 1 | 2 | 3;
  id?: string;
  headingRef?: Ref<HTMLHeadingElement>;
  note?: ReactNode;
  actions?: ReactNode;
  className?: string;
}) {
  const Heading = `h${level}` as "h1" | "h2" | "h3";
  return (
    <header className={cn("flex min-w-0 flex-col gap-1", className)}>
      <div className="flex min-h-10 flex-wrap items-center justify-between gap-x-6 gap-y-3">
        <Heading id={id} ref={headingRef} tabIndex={-1} className="min-w-0 type-title text-text outline-none">
          {title}
        </Heading>
        {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
      </div>
      {note !== undefined && <div className="flex min-h-[1lh] max-w-reading flex-wrap gap-x-4 gap-y-1 type-body text-text-muted">{note}</div>}
    </header>
  );
}
