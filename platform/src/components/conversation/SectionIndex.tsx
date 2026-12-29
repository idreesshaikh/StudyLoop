import { useEffect, useRef, useState } from "react";
import { cn } from "@/lib/cn";
import { CHOSEN_ROW } from "@/lib/layout";

/** The sections of a long dialog in a list that stays put, marking the one being read.
 * Each `id` is its heading's. */
export function SectionIndex({ sections }: { sections: { id: string; label: string }[] }) {
  const nav = useRef<HTMLElement>(null);
  /** Where the last choice from the list scrolled to. */
  const chosen = useRef(-1);
  const [reading, setReading] = useState("");
  const current = sections.some(({ id }) => id === reading) ? reading : sections[0]?.id;
  useEffect(() => {
    const body = nav.current?.parentElement;
    if (!body) return;
    const read = () => {
      // The last sections can't reach the top, so a choice from the list stands until the text is scrolled from there.
      if (body.scrollTop === chosen.current) return;
      const line = body.getBoundingClientRect().top + 48;
      const atEnd = body.scrollTop > 0 && body.scrollTop + body.clientHeight >= body.scrollHeight - 1;
      const above = atEnd ? sections : sections.filter(({ id }) => (document.getElementById(id)?.getBoundingClientRect().top ?? Infinity) <= line);
      setReading(above.at(-1)?.id ?? "");
    };
    read(); // the dialog may open part of the way down
    body.addEventListener("scroll", read, { passive: true });
    return () => body.removeEventListener("scroll", read);
  }, [sections]);
  return (
    <nav ref={nav} aria-label="Sections" className="form-index">
      {sections.map(({ id, label }) => (
        <button
          key={id}
          type="button"
          aria-current={current === id || undefined}
          className={cn("w-full rounded-control px-3 py-2 text-left type-body text-text hover:bg-fill", CHOSEN_ROW)}
          onClick={() => {
            const heading = document.getElementById(id);
            if (!heading) return;
            setReading(id);
            heading.scrollIntoView({ block: "start" });
            chosen.current = nav.current!.parentElement!.scrollTop;
            heading.focus({ preventScroll: true });
          }}
        >
          {label}
        </button>
      ))}
    </nav>
  );
}
