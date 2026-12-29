import { CircleAlert, CloudOff, Info } from "lucide-react";
import { cn } from "@/lib/cn";
import { Button } from "./button";

/* Shared notices: failed actions, offline state, and contextual information. */
const KINDS = {
  problem: { icon: CircleAlert, tone: "bg-critical-wash", ink: "text-critical" },
  offline: { icon: CloudOff, tone: "bg-fill", ink: "text-text-muted" },
  // Context, not a state: a grey icon and text on the page, no tinted box.
  note: { icon: Info, tone: "", ink: "text-text-muted" },
} as const;

export function Notice({
  kind = "note",
  action,
  onRetry,
  retrying,
  children,
  className,
  ...rest
}: {
  kind?: keyof typeof KINDS;
  /** What to do about it, usually one small secondary button. */
  action?: React.ReactNode;
  /** Offers "Try again". */
  onRetry?: () => void;
  retrying?: boolean;
  children: React.ReactNode;
  className?: string;
} & React.HTMLAttributes<HTMLDivElement>) {
  const { icon: Icon, tone, ink } = KINDS[kind];
  return (
    <div
      /* A problem interrupts; offline waits its turn; a note is silent.
       * `alert` cuts a screen reader off mid-sentence, which is right for
       * "your work did not happen". A failed refresh keeps the data on
       * screen, so `status` reports it politely. */
      role={kind === "problem" ? "alert" : kind === "offline" ? "status" : undefined}
      className={cn(
        "flex flex-wrap items-center gap-x-4 gap-y-2",
        kind !== "note" && "rounded-plate px-4 py-3",
        tone,
        className,
      )}
      {...rest}
    >
      <div className="flex min-w-0 flex-1 basis-64 items-start gap-3">
        <Icon aria-hidden className={cn("mt-0.5 size-4.5 shrink-0", ink)} />
        <div className="type-body min-w-0 flex-1 text-text">{children}</div>
      </div>
      {(action || onRetry) && (
        <div className="flex flex-wrap items-center gap-2">
          {action}
          {onRetry && <Button type="button" variant="secondary" size="sm" busy={retrying} onClick={() => onRetry()}>Try again</Button>}
        </div>
      )}
    </div>
  );
}

/* What is on its way. It waits a moment before it shows, so a quick answer never flashes it. */
export function Loading({ children, className }: { children: React.ReactNode; className?: string }) {
  return <p role="status" className={cn("loading type-body text-text-muted", className)}>{children}</p>;
}

/* Why the last action failed, in the free space beside its own button: showing it moves nothing. */
export function ActionError({ children, className }: { children?: React.ReactNode; className?: string }) {
  if (!children) return null;
  return <p role="alert" className={cn("min-w-0 flex-1 basis-48 type-note text-critical [overflow-wrap:anywhere]", className)}>{children}</p>;
}
