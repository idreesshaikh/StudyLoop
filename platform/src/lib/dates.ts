/* One way to write a moment, in the reader's own language and time zone.
 * Exports keep UTC; screens never show it. */

const parse = (value: string | null | undefined): Date | null => {
  if (!value) return null;
  const date = new Date(value);
  return Number.isFinite(date.getTime()) ? date : null;
};

const dayNumber = (date: Date) =>
  Math.floor(new Date(date.getFullYear(), date.getMonth(), date.getDate(), 12).getTime() / 86_400_000);

/** "today at 14:32", "yesterday at 09:05", "2 Dec at 14:32", "2 Dec 2025". */
export function whenLabel(value: string | null | undefined, now = new Date()): string {
  const date = parse(value);
  if (!date) return "";
  const time = date.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
  const ago = dayNumber(now) - dayNumber(date);
  if (ago === 0) return `today at ${time}`;
  if (ago === 1) return `yesterday at ${time}`;
  if (date.getFullYear() === now.getFullYear())
    return `${date.toLocaleDateString(undefined, { day: "numeric", month: "short" })} at ${time}`;
  return date.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
}

/** The full date and time: "7 Oct 2026 at 14:30". */
export function dateTimeLabel(value: Date | string): string {
  const date = typeof value === "string" ? parse(value) : value;
  if (!date || !Number.isFinite(date.getTime())) return "";
  return `${date.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" })} at ${timeLabel(date)}`;
}

/** The time alone, for "Updated 14:32". */
export function timeLabel(value: Date | string): string {
  const date = typeof value === "string" ? parse(value) : value;
  return date ? date.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" }) : "";
}
