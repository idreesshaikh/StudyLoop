import { line } from "@/lib/studySessions";
import type { SimilarStudy } from "@/lib/types";

/** Only scholarly identifiers belong in reader-facing provenance. Internal
 * corpus keys and requirement references are implementation details. */
function publicPaperReference(ref: string): string | null {
  const value = ref.trim();
  if (
    !value ||
    /^(corpus|pdf):/i.test(value) ||
    /^(FR|NFR|D)[-_]/i.test(value)
  ) {
    return null;
  }
  if (value.startsWith("arxiv:")) return `arXiv:${value.slice(6)}`;
  if (value.startsWith("doi:")) return `doi:${value.slice(4)}`;
  return value;
}

type PaperLookup = { arxivId: string } | { doi: string };

const DOI = /\b10\.\d{4,9}\/[^\s"“”]+/gi;
const ARXIV_NEW = /(?<![\d.])(\d{4}\.\d{4,5})(?:v\d+)?(?![\d])/gi;
const ARXIV_OLD = /\b([a-z]+(?:-[a-z]+)?(?:\.[a-z]{2})?\/\d{7})(?:v\d+)?(?!\d)/gi;
/* Sites whose links and stamps carry a bare arXiv number. */
const ARXIV_CONTEXT = /arxiv|ar5iv|alphaxiv|huggingface\.co\/papers/i;
const HOST = /^(?:[a-z]+:\/\/)?((?:[a-z\d-]+\.)+[a-z]{2,})(?=[/:?#]|$)/i;
/* What publishers append to the DOI in their own addresses. */
const PAGE_SUFFIX =
  /(?:\/(?:full|fulltext|abstract|abs|summary|pdf|pdfft|epdf|epub|html|meta|references|citations|figures|supplementary|tables)(?:\/\d+)?|\.pdf|\.html?|(?:v\d+)?\.(?:full|abstract)(?:\.pdf)?|v\d+)$/i;

function decoded(text: string): string {
  try {
    return decodeURIComponent(text);
  } catch {
    return text;
  }
}

/** Punctuation around a pasted DOI, and brackets it never opened. */
function trimDoi(text: string): string {
  let doi = text;
  for (;;) {
    const end = doi.at(-1) ?? "";
    const open = { ")": "(", "]": "[", ">": "<", "}": "{" }[end];
    const unopened = open !== undefined && doi.split(open).length < doi.split(end).length;
    if (!unopened && !/[.,;:'’*/]/.test(end)) return doi;
    doi = doi.slice(0, -1);
  }
}

function doiFrom(match: string, inLink: boolean): string {
  let doi = trimDoi(inLink ? match.split(/[?#&]/)[0] : match);
  if (inLink) while (PAGE_SUFFIX.test(doi)) doi = trimDoi(doi.replace(PAGE_SUFFIX, ""));
  return doi;
}

/** Find the paper in whatever a researcher pastes: a link from any site that
 * carries a DOI, an arXiv link or stamp, a bare identifier, or a reference
 * with one of them inside. Anything else is words to search for, but a link
 * without a DOI, which says why it can't be looked up. */
export function paperLookupInput(raw: string): PaperLookup | { words: string } | { problem: string } {
  const text = decoded(raw.trim());
  const host = HOST.exec(text)?.[1].replace(/^www\./i, "").toLowerCase();

  const found = new Map<string, PaperLookup>();
  let rest = text;
  for (const { 0: match, index } of text.matchAll(DOI)) {
    const word = text.slice(0, index).split(/\s/).at(-1) ?? "";
    const doi = doiFrom(match, word.includes("/") || word.includes("="));
    const arxiv = /^10\.48550\/arxiv\.(.+?)(?:v\d+)?$/i.exec(doi)?.[1];
    const lookup = arxiv ? { arxivId: arxiv } : { doi };
    found.set((arxiv ?? doi).toLowerCase(), lookup);
    rest = rest.replace(match, " ");
  }
  const nature = /nature\.com\/articles\/(s?\d[\w-]+)/i.exec(rest)?.[1];
  if (nature) found.set(nature, { doi: `10.1038/${nature.toLowerCase()}` });
  const bare = /^\W*(?:\d{4}\.\d{4,5}|[a-z.-]+\/\d{7})(?:v\d+)?(?:\.pdf)?\W*$/i.test(rest);
  if (bare || ARXIV_CONTEXT.test(rest))
    for (const [, id] of [...rest.matchAll(ARXIV_NEW), ...rest.matchAll(ARXIV_OLD)])
      found.set(id.toLowerCase(), { arxivId: id });

  const [only, second] = found.values();
  if (second) return { problem: "That contains more than one paper. Add them one at a time." };
  if (only) return only;
  return host
    ? { problem: `There’s no DOI in this ${host} link. Paste the DOI from the paper’s page, or upload the PDF.` }
    : { words: text };
}

/** Whether a paper already in the study is the one being looked up. */
export function matchesLookup(
  paper: { paperRef: string; doi?: string; arxivId?: string },
  lookup: PaperLookup,
): boolean {
  const same = (a: string | undefined, b: string) => a?.toLowerCase() === b.toLowerCase();
  return "doi" in lookup
    ? same(paper.doi, lookup.doi) || same(paper.paperRef, `doi:${lookup.doi}`)
    : same(paper.arxivId, lookup.arxivId) || same(paper.paperRef, `arxiv:${lookup.arxivId}`);
}

export function paperSourceHref(paper: {
  paperRef: string;
  url?: string;
}): string | null {
  if (paper.paperRef.startsWith("arxiv:"))
    return `https://arxiv.org/abs/${paper.paperRef.slice(6)}`;
  if (paper.paperRef.startsWith("doi:"))
    return `https://doi.org/${paper.paperRef.slice(4)}`;
  if (paper.url) {
    try {
      const url = new URL(paper.url);
      if (["http:", "https:"].includes(url.protocol)) return url.href;
    } catch {
      /* Use the scholarly identifier when source metadata has no URL. */
    }
  }
  return null;
}

export function paperIdentifier(paper: {
  paperRef: string;
  doi?: string;
  arxivId?: string;
}): string | null {
  if (paper.doi) return `doi:${paper.doi.replace(/^doi:/i, "")}`;
  if (paper.arxivId) return `arXiv:${paper.arxivId.replace(/^arxiv:/i, "")}`;
  return publicPaperReference(paper.paperRef);
}

export function paperAuthorSummary(authors: string[] = []): string {
  return authors.length > 1 ? `${authors[0]} et al.` : (authors[0] ?? "");
}

/** Keep source text intact while making common abstract formatting readable. */
export function readableAbstract(text: string): string {
  return text.replace(
    /\\(?:textsc|textit|textbf|textrm|emph)\{([^{}]*)\}/g,
    "$1",
  );
}

const DESIGNS = { within: "within-subjects", between: "between-subjects" };

/** Who took part in a published study, and how, as its abstract says. */
export const howStudied = ({ people, design }: Pick<SimilarStudy, "people" | "design">): string => line(people, design ? DESIGNS[design] : undefined);
