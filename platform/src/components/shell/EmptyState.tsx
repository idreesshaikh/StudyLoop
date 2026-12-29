import type { ReactNode } from "react";
import { cn } from "@/lib/cn";

/* Explain what will appear here and the action that starts it. */
export function EmptyState({
  title,
  line,
  action,
  className,
  headingLevel = 2,
}: {
  title?: string;
  /** 3 inside a page that already has its own h2, so the outline doesn't put the empty state level with it. */
  headingLevel?: 2 | 3 | 4;
  /* A node, not a string: an empty state often has to name the exact field or
   * metric that is missing, and an identifier is set in the measurement voice
   * rather than in prose. */
  line: ReactNode;
  action?: ReactNode;
  className?: string;
}) {
  const Heading = `h${headingLevel}` as "h2" | "h3" | "h4";
  return (
    <div className={cn("flex flex-col items-center gap-4 px-6 py-12 text-center", className)}>
      <div className="flex max-w-md flex-col gap-1.5">
        {title && <Heading className="type-subhead text-balance text-text">{title}</Heading>}
        <p className="type-body text-text-muted">{line}</p>
      </div>
      {action}
    </div>
  );
}
