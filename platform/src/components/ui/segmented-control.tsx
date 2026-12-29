import { cn } from "@/lib/cn";

/* Picks one of a few short options: a radio group drawn as a segmented control
 * (`.segmented` in index.css).
 * Keyboard: the selected segment is the tab stop; arrow keys move and select
 * (roving tabindex, WAI-ARIA radiogroup). */

interface SegmentOption<T extends string> {
  value: T;
  label: string;
  /** Optional longer description for the segment's title/tooltip. */
  hint?: string;
}

interface SegmentedControlProps<T extends string> {
  value: T;
  onChange: (value: T) => void;
  options: SegmentOption<T>[];
  "aria-label": string;
  className?: string;
}

export function SegmentedControl<T extends string>({
  value,
  onChange,
  options,
  className,
  "aria-label": ariaLabel,
}: SegmentedControlProps<T>) {
  return (
    <div
      role="radiogroup"
      aria-label={ariaLabel}
      className={cn("segmented", className)}
    >
      {options.map((o, index) => {
        const selected = o.value === value;
        return (
          <button
            key={o.value}
            type="button"
            role="radio"
            aria-checked={selected}
            tabIndex={selected ? 0 : -1}
            title={o.hint}
            onClick={() => onChange(o.value)}
            onKeyDown={(e) => {
              const next = e.key === "Home" ? 0 : e.key === "End" ? options.length - 1 :
                ["ArrowRight", "ArrowDown"].includes(e.key) ? (index + 1) % options.length :
                ["ArrowLeft", "ArrowUp"].includes(e.key) ? (index - 1 + options.length) % options.length : null;
              if (next === null) return;
              e.preventDefault();
              e.currentTarget.parentElement?.querySelectorAll<HTMLButtonElement>('[role="radio"]')[next]?.focus();
              onChange(options[next].value);
            }}
            data-label={o.label}
            className="segment type-control"
          >
            {o.label}
          </button>
        );
      })}
    </div>
  );
}
