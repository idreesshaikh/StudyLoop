/* Typed numbers. A number field keeps exactly what the person typed and the
 * form holds the number it means (or null), so a round trip through Number()
 * can never rewrite "0.0" as "0" or "-0" as "0" mid-word. A dot or a comma
 * is a decimal separator; a separator repeated in groups of three is digit
 * grouping ("1.000.000", "1 000"). One separator before exactly three digits
 * ("1,500") could be either, so it means what it means where the reader is. */

const SPACES = /[\s\u00a0\u202f'\u2019]/g;
/** The character that groups digits in this browser's language. */
const GROUP = new Intl.NumberFormat().formatToParts(1_234_567).find((p) => p.type === "group")?.value;

/** The number `text` means, or null while it is empty or not a number yet. */
export function parseNumberText(text: string, { integer = false }: { integer?: boolean } = {}): number | null {
  let s = text.replace(SPACES, "").replace(/\u2212/g, "-");
  if (!s) return null;
  const commas = (s.match(/,/g) ?? []).length;
  const dots = (s.match(/\./g) ?? []).length;
  if (commas && dots) {
    // The last separator is the decimal one: "1,000.5" and "1.000,5".
    const decimal = s.lastIndexOf(",") > s.lastIndexOf(".") ? "," : ".";
    const group = decimal === "," ? "." : ",";
    if ((decimal === "," ? commas : dots) > 1) return null;
    s = s.split(group).join("").replace(decimal, ".");
  } else if (commas + dots > 1 || (/^[+-]?[1-9]\d{0,2}[,.]\d{3}$/.test(s) && (integer || s.includes(GROUP ?? " ")))) {
    // Only grouping: every group after the first has three digits.
    if (!/^[+-]?\d{1,3}([,.]\d{3})+$/.test(s)) return null;
    s = s.replace(/[,.]/g, "");
  } else {
    s = s.replace(",", ".");
  }
  if (!/^[+-]?(\d+\.?\d*|\.\d+)$/.test(s)) return null;
  const value = Number(s);
  if (!Number.isFinite(value)) return null;
  return value === 0 ? 0 : value; // never report -0
}

/** Removes binary noise: 0.07 × 100 is 7.000000000000001. */
export const tidy = (value: number) => Number(value.toPrecision(12));

/** A number as the reader writes it, without digit grouping, for a field. */
export function formatNumberText(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "";
  return tidy(value).toLocaleString(undefined, { useGrouping: false, maximumFractionDigits: 12 });
}

/** Two numbers that only differ by binary noise are the same number. */
export function sameNumber(a: number | null, b: number | null): boolean {
  if (a === null || b === null) return a === b;
  return Math.abs(a - b) <= 1e-9 * Math.max(1, Math.abs(a), Math.abs(b));
}
