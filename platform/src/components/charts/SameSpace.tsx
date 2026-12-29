import type { ReactNode } from "react";
import { cn } from "@/lib/cn";

/* Two ways to see the same values in one space. The chart sets the size; the
 * table takes exactly that place and scrolls inside it, so switching between
 * them never moves what is around them. It fades out where more follows. */
export function SameSpace({
  showTable,
  chart,
  table,
  className,
}: {
  showTable: boolean;
  chart: ReactNode;
  table: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("relative flex min-h-44 min-w-0 flex-col", className)}>
      <div className={cn("flex min-h-0 min-w-0 flex-1 flex-col", showTable && "invisible print:hidden")}>{chart}</div>
      {showTable && <div className="absolute inset-0 overflow-y-auto pb-8 [mask-image:linear-gradient(to_top,transparent,black_2rem)] print:static print:[mask-image:none]">{table}</div>}
    </div>
  );
}
