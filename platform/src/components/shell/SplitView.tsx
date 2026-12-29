import { useEffect, useRef, type ReactNode } from "react";
import { ChevronLeft } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/cn";

/** The tile a list and what is chosen from it stand on. */
export const SPLIT = "sheet grid min-w-0 overflow-hidden md:h-[var(--split-h)] md:grid-cols-[19rem_minmax(0,1fr)] short:h-auto";

/* A list with what is chosen from it beside it. On a phone the two take turns,
 * and the focus goes along. */
export function SplitView({
  listName,
  list,
  reading,
  onBack,
  children,
}: {
  /** Names the way back to the list. */
  listName: string;
  list: ReactNode;
  /** On a phone: what is chosen is on screen, not the list. */
  reading: boolean;
  onBack: () => void;
  children: ReactNode;
}) {
  const side = useRef<HTMLDivElement>(null);
  const pane = useRef<HTMLDivElement>(null);
  const wasReading = useRef(reading);
  useEffect(() => {
    if (reading && side.current?.offsetParent === null) pane.current?.querySelector("h3")?.focus();
    if (!reading && wasReading.current) side.current?.querySelector<HTMLElement>("[aria-current]")?.focus();
    wasReading.current = reading;
  }, [reading]);

  return (
    <div className={SPLIT}>
      <div ref={side} className={cn("flex min-h-0 min-w-0 flex-col md:border-r md:border-border", reading && "max-md:hidden")}>
        {list}
      </div>
      <div ref={pane} className={cn("flex min-h-0 min-w-0 flex-col", !reading && "max-md:hidden")}>
        <div className="flex shrink-0 items-center border-b border-border px-2 py-1 md:hidden">
          <Button variant="plain" size="sm" className="px-2" onClick={onBack}><ChevronLeft aria-hidden /> {listName}</Button>
        </div>
        {children}
      </div>
    </div>
  );
}
