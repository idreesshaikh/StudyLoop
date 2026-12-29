// The parts of a study's own page and where each is in the viewport, so StudyTrace can tell what of a guide people looked
// at and what they missed while they scrolled through it: every heading, paragraph, list item, table row, code block and
// picture of the page's main content. A part is told once, with the part before it, the headings above it and how its
// text begins; after that a layout only gives its number and its box, as chat-layout does for an AI chat. What the
// browser doesn't draw (a closed tab or fold) is no part until it is there, and one with something else on top of it has
// no box.

import { clipped, viewport, type Edges } from "./chat-layout";

export interface PagePart { part: number; after: number; kind: string; section: string; text: string; words: number }
export interface PartBox { part: number; box: number[] }

const HEADING = "h1, h2, h3, h4, h5, h6";
const WHOLE = `pre, ${HEADING}, tr:not(:has(p, pre, li, ${HEADING}, table))`; // one part each, whatever is inside
const AROUND = "nav, footer, aside:has(nav), [role=navigation], [role=banner], [role=contentinfo], [role=complementary]";
const NO_TEXT = `script, style, noscript, template, select, textarea, button:not(:is(${HEADING}) button), [aria-hidden=true], [contenteditable]:not([contenteditable=false])`;
const PICTURE = "img, video, canvas, svg, iframe";
const ANCHOR = /^\s*[#¶§]\s*$/; // the sign beside a heading that links to it
const PICTURE_PX = 40; // smaller ones are icons
const MAX_PARTS = 5000;
const TEXT_CHARS = 120;
const SECTION_CHARS = 200;
// An app changes its address before its content: for so long at most the parts of the page before are not this page's,
// and for so long once something new is there.
const STALE_MS = 4000;
const SWAP_MS = 1000;

const tidy = (text: string): string => text.trim().replace(/\s+/g, " ");
/** What stays the same while a clock or a counter runs. */
const still = (text: string): string => text.replace(/\d+/g, "0");
const kindOf = (node: Element): string =>
  node.matches(HEADING) ? "heading" : node.matches("pre") ? "code" : node.matches("tr") ? "table"
    : node.matches(PICTURE) ? "picture" : node.closest("li, dt, dd") ? "list" : "text";
/** Too small to be seen: the text for screen readers alone, or what a fold of no height holds. */
const flat = ({ width, height }: { width: number; height: number }): boolean => width <= 1 || height <= 1;

/** What says what a picture is: its description, else its file. */
function captionOf(node: Element): string {
  const said = node.getAttribute("alt") || node.getAttribute("title") || node.getAttribute("aria-label");
  if (said?.trim()) return said;
  const file = node instanceof HTMLImageElement || node instanceof HTMLVideoElement ? node.currentSrc || node.src : node.getAttribute("src") ?? "";
  return /^(data|blob):/.test(file) ? "" : file.split(/[?#]/)[0].split("/").pop() ?? "";
}

/** Where the page's own content is: its only article, else its main element, else all of it. */
function content(): Element {
  const main = document.querySelector("main, [role=main]");
  const articles = (main ?? document).querySelectorAll("article");
  return (articles.length === 1 ? articles[0] : main) ?? document.body;
}

interface Found { node: Element; texts: Text[]; said: string; line: Element | null }
interface Known { part: number; kind: string; text: string }

export class PageParts {
  private numbers = new Map<string, number[]>(); // by what a part is and where it stands
  private known = new WeakMap<Element, Known>();
  private there = new Map<number, { node: Element; texts: Text[] | null; within: Element | null }>();
  private count = 0;
  private since = performance.now();
  private swapped = 0;

  /** `before`: the page this one took the place of without loading. */
  constructor(private before?: PageParts) {}

  /** Whether the page before may still be on the screen: look again. */
  get waiting(): boolean {
    const now = performance.now();
    if (this.before && (now - this.since >= STALE_MS || (this.swapped && now - this.swapped >= SWAP_MS))) this.before = undefined;
    return !!this.before;
  }

  /** Looks through the page again, but not in what `except` matches. The parts that were not there before. */
  find(except: string): PagePart[] {
    const root = content();
    const around = root === document.body ? `${AROUND}, header, aside` : AROUND;
    const blocks = new Map<Element, Element>();
    const scrollers = new Map<Element, Element | null>();
    /** The nearest element around that starts a line of its own: a paragraph, whatever it is made of. */
    const blockOf = (node: Element): Element => {
      let block = blocks.get(node);
      if (!block) {
        const inline = node !== root && node.parentElement && /^(inline|contents|ruby)/.test(getComputedStyle(node).display);
        block = inline ? blockOf(node.parentElement!) : node;
        blocks.set(node, block);
      }
      return block;
    };
    const scrollerOf = (node: Element | null): Element | null => {
      if (!node || node === document.body || node === document.documentElement) return null;
      let found = scrollers.get(node);
      if (found === undefined) {
        const { overflowX, overflowY } = getComputedStyle(node);
        found = /(auto|scroll|hidden|clip)/.test(overflowX + overflowY) ? node : scrollerOf(node.parentElement);
        scrollers.set(node, found);
      }
      return found;
    };

    const found = new Map<Element, Found>(); // in the page's order
    let last: Found | undefined;
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, (node) => {
      if (!(node instanceof Element)) return NodeFilter.FILTER_ACCEPT;
      if (node.matches(`${NO_TEXT}, ${except}`) || (node !== root && node.matches(around)) || (node.matches("a") && ANCHOR.test(node.textContent ?? ""))) return NodeFilter.FILTER_REJECT;
      return node.matches(`br, ${PICTURE}`) ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_SKIP;
    });
    while (walker.nextNode() && found.size < MAX_PARTS) {
      const node = walker.currentNode;
      if (node instanceof Element) {
        if (node.matches("br")) { if (last) last.said += " "; continue; }
        const { width, height } = node.getBoundingClientRect();
        if (width >= PICTURE_PX && height >= PICTURE_PX && !node.parentElement?.closest(PICTURE)) found.set(node, { node, texts: [], said: captionOf(node), line: null });
        continue;
      }
      const parent = node.parentElement;
      if (!parent || parent.closest("svg")) continue;
      const whole = parent.closest(WHOLE);
      const line = blockOf(parent);
      const block = whole && root.contains(whole) ? whole : line;
      const said = node.nodeValue ?? "";
      const before = found.get(block);
      // Left out: the space between two blocks, and what isn't drawn.
      if (said.trim() ? !parent.checkVisibility({ visibilityProperty: true }) || flat(parent.getBoundingClientRect()) : !before) continue;
      last = before ?? { node: block, texts: [], said: "", line };
      if (!before) found.set(block, last);
      last.said += last.line === line ? said : ` ${said}`; // a table's cells are lines of their own
      last.line = line;
      if (said.trim()) last.texts.push(node as Text);
    }

    const aroundOthers = new Set<Element>(); // such as a list item with a list of its own in it
    for (const node of found.keys()) {
      let up = node.parentElement;
      while (up && !found.has(up)) up = up.parentElement;
      if (up) aroundOthers.add(up);
    }

    let parts = Array.from(found.values(), (one) => ({ ...one, kind: kindOf(one.node), all: tidy(one.said), within: scrollerOf(one.node.parentElement) }))
      .filter(({ within }) => !within || !flat(within.getBoundingClientRect()));
    if (this.waiting) {
      const fresh = parts.filter(({ node, kind, all }) => !this.before!.is(node, kind, all));
      if (fresh.length && !this.swapped) this.swapped = performance.now();
      parts = fresh;
    }

    const above: string[] = [];
    const told: PagePart[] = [];
    const taken = new Set(parts.filter(({ node, kind, all }) => this.is(node, kind, all)).map(({ node }) => this.known.get(node)!.part));
    this.there.clear();
    let after = 0;
    for (const { node, texts, kind, all, within } of parts) {
      const text = all.slice(0, TEXT_CHARS);
      if (kind === "heading") {
        const level = Number(node.tagName[1]) - 1;
        above.length = level; // the headings under the last one of this level no longer hold
        above[level] = text;
      }
      let part = this.is(node, kind, all) ? this.known.get(node)!.part : 0;
      if (!part) { // new, or the page drew it again
        const section = above.filter(Boolean).join(" › ").slice(0, SECTION_CHARS);
        const what = JSON.stringify([kind, section, text]);
        const same = this.numbers.get(what) ?? [];
        part = same.find((number) => !taken.has(number)) ?? 0;
        if (!part) {
          if (this.count >= MAX_PARTS) continue;
          part = ++this.count;
          this.numbers.set(what, [...same, part]);
          told.push({ part, after, kind, section, text, words: all ? all.split(" ").length : 0 });
        }
        taken.add(part);
      }
      this.known.set(node, { part, kind, text: still(text) });
      after = part;
      // One with other parts in it is only as large as its own words.
      this.there.set(part, { node, texts: aroundOthers.has(node) && texts.length ? texts : null, within });
    }
    return told;
  }

  /** Whether the element is still the part it was, a clock or counter in it aside. */
  private is(node: Element, kind: string, all: string): boolean {
    const known = this.known.get(node);
    return known?.kind === kind && known.text === still(all.slice(0, TEXT_CHARS));
  }

  /** The boxes of the parts in view, in CSS pixels from the viewport's top left. */
  boxes(): PartBox[] {
    const boxes: PartBox[] = [];
    const clips = new Map<Element | null, Edges>([[null, viewport()]]);
    for (const [part, { node, texts, within }] of this.there) {
      if (!node.isConnected) continue;
      let clip = clips.get(within);
      if (!clip) {
        const r = within!.getBoundingClientRect();
        const v = viewport();
        clip = { left: Math.max(v.left, r.left), top: Math.max(v.top, r.top), right: Math.min(v.right, r.right), bottom: Math.min(v.bottom, r.bottom) };
        clips.set(within, clip);
      }
      const whole = node.getBoundingClientRect();
      if (whole.bottom <= clip.top || whole.top >= clip.bottom) continue;
      const box = clipped(texts ? texts.flatMap((text) => {
        const range = document.createRange();
        range.selectNodeContents(text);
        return [...range.getClientRects()];
      }) : [whole], clip);
      if (!box) continue;
      const [x, y, width, height] = box;
      const drawn = (down: number): boolean => {
        const top = document.elementFromPoint(x + width / 2, down);
        return !!top && (node.contains(top) || top.contains(node));
      };
      if (![0.5, 0.1, 0.9].some((share) => drawn(y + height * share))) continue;
      // Without what is under a header or a notice that stays in place.
      let [from, to] = [y, y + height];
      while (to - from > 8 && !drawn(from + 1)) from += 8;
      while (to - from > 8 && !drawn(to - 1)) to -= 8;
      boxes.push({ part, box: [x, from, width, to - from] });
    }
    return boxes;
  }
}
