import type { ReactNode } from "react";

/** A page with nothing to show but why, and the one way on: a wrong address, a deleted study, a page that broke. */
export function PageMessage({ title, line, action }: { title: string; line: string; action: ReactNode }) {
  return (
    <div role="alert" className="mx-auto flex min-h-full max-w-narrow flex-col items-center justify-center gap-4 p-gutter text-center">
      <h1 className="type-title text-text">{title}</h1>
      <p className="type-body text-balance text-text-muted">{line}</p>
      {action}
    </div>
  );
}
