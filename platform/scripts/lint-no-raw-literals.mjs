#!/usr/bin/env node
/* Guards the token system: no raw hex / ms / px values, and no raw type
 * sizes, in components.
 * Tokens live in src/styles/*.css; every other file consumes them through
 * Tailwind utilities or var().
 *
 * Flags, in .ts/.tsx under src/ (excluding styles/):
 *   - hex colours   (#fff, #4338ca, #4338caff)
 *   - px literals    (12px), including Tailwind arbitrary values [12px]
 *   - ms/s durations (200ms, 0.4s)
 *   - raw type sizes  (text-xs, text-sm, text-[0.65rem])  -  size is a role
 *   - custom properties that no stylesheet defines, and names put together at
 *     run time (`var(--series-${n})`), which no search finds
 * Tailwind scale utilities (size-2.5, min-h-11, max-w-40) are unitless and
 * pass. Exit 1 on any hit. */
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";

const ROOT = new URL("../src", import.meta.url).pathname;
const SKIP_DIR = /\/styles$/;
const PATTERNS = [
  { name: "raw hex colour", re: /#[0-9a-fA-F]{3,8}\b/g },
  { name: "raw px literal", re: /\b\d+(?:\.\d+)?px\b/g },
  { name: "raw ms/s duration", re: /\b\d+(?:\.\d+)?m?s\b/g },
  /* Type size is a ROLE, not a utility. Tailwind's own text-* scale and any
   * arbitrary text-[…] size both bypass the nine roles in index.css, which is
   * where family, leading, weight and numeral behaviour are decided together
   *  -  `font-mono text-xs` in particular looked right and silently shipped
   * proportional figures, so a column of measurements did not line up. Colour
   * utilities (text-text-muted, text-accent) are untouched: only a SIZE is
   * flagged. */
  {
    name: "raw type size (use a type-* role: index.css)",
    re: /\btext-(?:xs|sm|base|lg|xl|[2-9]xl|\[[^\]]+\])\b/g,
  },
];

function walk(dir) {
  const out = [];
  for (const entry of readdirSync(dir)) {
    const p = join(dir, entry);
    if (statSync(p).isDirectory()) {
      if (!SKIP_DIR.test(p)) out.push(...walk(p));
    } else if (/\.(ts|tsx)$/.test(p)) {
      out.push(p);
    }
  }
  return out;
}

/* Strip comments so prose may reference durations/colours by name.
 * Tracks /* … *​/ across lines; drops // to end of line. Returns one
 * code-only string per source line (same length as input). */
function stripComments(src) {
  const out = [];
  let inBlock = false;
  for (let line of src.split("\n")) {
    let code = "";
    for (let i = 0; i < line.length; i++) {
      const two = line.slice(i, i + 2);
      if (inBlock) {
        if (two === "*/") {
          inBlock = false;
          i++;
        }
        continue;
      }
      if (two === "/*") {
        inBlock = true;
        i++;
        continue;
      }
      if (two === "//") break;
      code += line[i];
    }
    out.push(code);
  }
  return out;
}

const styles = readdirSync(join(ROOT, "styles")).map((name) => readFileSync(join(ROOT, "styles", name), "utf8")).join("\n");
const files = walk(ROOT).map((file) => [file, stripComments(readFileSync(file, "utf8"))]);
/* Set on its popups by the component library. */
const FROM_LIBRARY = ["--available-height", "--anchor-width", "--transform-origin"];
const defined = new Set([...FROM_LIBRARY, ...[styles, ...files.map(([, code]) => code.join("\n"))].flatMap((text) => text.match(/(?<!var\()--[\w-]+(?=["']?\s*[:,\]])/g) ?? [])]);

let hits = 0;
const missing = (where, text) => {
  for (const [, name, next] of text.matchAll(/var\((--[\w-]*)(\$?)/g)) {
    if (!next && defined.has(name)) continue;
    console.error(`${where}  ${next ? "custom property named at run time" : "undefined custom property"} "${name}"`);
    hits++;
  }
};
styles.split("\n").forEach((line, i) => missing(`styles:${i + 1}`, line));
for (const [file, code] of files) {
  code.forEach((line, i) => {
    missing(`${file}:${i + 1}`, line);
    for (const { name, re } of PATTERNS) {
      re.lastIndex = 0;
      const m = re.exec(line);
      if (m) {
        console.error(
          `${file}:${i + 1}  ${name} "${m[0]}"  -  use a token instead`,
        );
        hits++;
      }
    }
  });
}

if (hits > 0) {
  console.error(`\n✗ ${hits} problem(s) found. Use the design tokens in src/styles.`);
  process.exit(1);
}
console.log("✓ no raw visual literals, type sizes or missing tokens");
