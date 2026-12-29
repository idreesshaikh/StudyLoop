import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { SearchField } from "@/components/ui/search-field";
import { announce } from "@/lib/announce";
import { cn } from "@/lib/cn";
import { CHOSEN_ROW } from "@/lib/layout";
import { count } from "@/lib/sessionReview";

interface ItemGroup<T> {
  label: string;
  /** The label is said above its rows. */
  headed?: boolean;
  items: T[];
}

/* The list of a split view. Up and down move through it, and Tab passes it in
 * one step. */
export function ItemList<T>({
  groups,
  noun,
  keyOf,
  matches,
  searchable,
  selected,
  onSelect,
  onFound,
  none,
  children,
}: {
  groups: ItemGroup<T>[];
  /** What one row is, as in "Search papers". */
  noun: string;
  keyOf: (item: T) => string;
  matches: (item: T, query: string) => boolean;
  /** Long enough for a search to help. */
  searchable: boolean;
  selected?: string;
  onSelect: (item: T) => void;
  /** A search left out what is open beside the list: this is its first match. */
  onFound: (item: T) => void;
  /** Said while there are no rows at all. */
  none?: ReactNode;
  children: (item: T) => ReactNode;
}) {
  const [typed, setTyped] = useState("");
  const query = searchable ? typed.trim() : "";
  const box = useRef<HTMLDivElement>(null);
  const id = useId();
  const shown = groups
    .map((group) => ({ ...group, items: query ? group.items.filter((item) => matches(item, query)) : group.items }))
    .filter((group) => group.items.length);
  const keys = shown.flatMap((group) => group.items.map(keyOf));
  const stop = selected && keys.includes(selected) ? selected : keys[0];

  // What was opened from elsewhere is brought into view, without moving the page.
  useEffect(() => {
    const row = box.current?.querySelector<HTMLElement>("[aria-current]");
    if (!row || !box.current) return;
    const [top, bottom] = [row.offsetTop, row.offsetTop + row.offsetHeight];
    const { scrollTop, clientHeight } = box.current;
    if (top < scrollTop || bottom > scrollTop + clientHeight) box.current.scrollTop = (top + bottom - clientHeight) / 2;
  }, [selected, query]);

  /* Say how a search went once typing pauses, not at every letter. */
  useEffect(() => {
    if (!query) return;
    const timer = setTimeout(() => announce(keys.length ? count(keys.length, `matching ${noun}`) : `No matching ${noun}s`), 600);
    return () => clearTimeout(timer);
  }, [query, keys.length, noun]);

  const search = (text: string) => {
    setTyped(text);
    const found = text.trim() ? groups.flatMap(({ items }) => items).filter((item) => matches(item, text.trim())) : [];
    if (found.length && !found.some((item) => keyOf(item) === selected)) onFound(found[0]);
  };
  const move = (event: KeyboardEvent) => {
    const step = { ArrowUp: -1, ArrowDown: 1 }[event.key];
    if (!step) return;
    event.preventDefault();
    const rows = [...(box.current?.querySelectorAll("button") ?? [])];
    const next = rows[rows.indexOf(document.activeElement as HTMLButtonElement) + step];
    next?.focus();
    next?.click();
  };

  return (
    <>
      {searchable && (
        <div className="shrink-0 border-b border-border px-4 py-3">
          <SearchField label={`Search ${noun}s`} value={typed} onChange={search} />
        </div>
      )}
      <div ref={box} onKeyDown={move} className="scroll-region relative min-h-0 flex-1 overflow-y-auto overscroll-contain p-2 short:overflow-visible">
        {shown.map(({ label, headed, items }, index) => (
          <div key={label}>
            {headed && (
              <h4 id={id + index} className="px-3 pb-1 pt-2 type-caption text-text-muted">{label} ({items.length})</h4>
            )}
            <ul aria-label={headed ? undefined : label} aria-labelledby={headed ? id + index : undefined} className="flex flex-col gap-0.5">
              {items.map((item) => {
                const key = keyOf(item);
                return (
                  <li key={key}>
                    <button
                      type="button"
                      tabIndex={key === stop ? 0 : -1}
                      aria-current={key === selected ? "true" : undefined}
                      onClick={() => onSelect(item)}
                      className={cn("w-full rounded-control px-3 py-2 text-left transition-colors duration-fast hover:bg-fill active:bg-fill-hover", CHOSEN_ROW)}
                    >
                      {children(item)}
                    </button>
                  </li>
                );
              })}
            </ul>
          </div>
        ))}
        {!keys.length && <p className="px-3 py-2 type-body text-text-muted">{query ? `No ${noun} matches.` : none}</p>}
      </div>
    </>
  );
}
