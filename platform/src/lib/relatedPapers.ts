import type { GraphNode, PaperGraph } from "@/lib/studyApi";
import { inWords } from "@/lib/uiText";

/* The work around a study's papers. An edge of `references` means its source
 * cites its target, `citations` the reverse, and any other kind that the two
 * resemble each other. */

type Relation = "citedBy" | "cites" | "similar";

const RELATIONS: { relation: Relation; group: string; says: string }[] = [
  { relation: "citedBy", group: "Cited by your papers", says: "Cited by" },
  { relation: "cites", group: "Citing your papers", says: "Cites" },
  { relation: "similar", group: "Similar to your papers", says: "Similar to" },
];

/** A paper that isn't in the study, with the study papers it is connected to. */
export interface RelatedPaper extends GraphNode {
  relations: Record<Relation, Set<GraphNode>>;
}

/** How many of the study's papers it is connected to. */
export const connections = ({ relations }: RelatedPaper) => new Set(Object.values(relations).flatMap((papers) => [...papers])).size;

/** The related papers, first those connected to most of the study's papers, then the most cited. */
export function relatedPapers({ nodes, edges }: PaperGraph): RelatedPaper[] {
  const byRef = new Map(nodes.map((node) => [node.paperRef, node]));
  const found = new Map<string, RelatedPaper>();
  for (const { src, dst, kind } of edges) {
    const from = byRef.get(src);
    const to = byRef.get(dst);
    if (!from || !to || from.ingested === to.ingested) continue;
    const [own, other] = from.ingested ? [from, to] : [to, from];
    const cited = { references: to, citations: from }[kind as string];
    const paper = found.get(other.paperRef) ?? { ...other, relations: { citedBy: new Set(), cites: new Set(), similar: new Set() } };
    paper.relations[!cited ? "similar" : cited === other ? "citedBy" : "cites"].add(own);
    found.set(other.paperRef, paper);
  }
  return [...found.values()].sort(
    (a, b) => connections(b) - connections(a) || (b.citationCount ?? 0) - (a.citationCount ?? 0) || a.title.localeCompare(b.title),
  );
}

/** Each paper once, under the first relation it has. */
export const byRelation = (papers: RelatedPaper[]) =>
  RELATIONS.map(({ relation, group }, index) => ({
    label: group,
    headed: true,
    items: papers.filter(({ relations }) => relations[relation].size && !RELATIONS.slice(0, index).some((earlier) => relations[earlier.relation].size)),
  }));

/** "Lee et al. (2024)", or the title of a paper without authors. */
function shortName({ title, authors, year }: GraphNode): string {
  const surname = authors?.[0]?.trim().split(/\s+/).pop();
  if (!surname) return `“${title || "Untitled paper"}”`;
  return `${surname}${authors!.length > 1 ? " et al." : ""}${year ? ` (${year})` : ""}`;
}

/** "Cited by Lee et al. (2024) and Smith (2020)", one line for each relation. */
export const relationLines = ({ relations }: RelatedPaper) =>
  RELATIONS.filter(({ relation }) => relations[relation].size).map(({ relation, says }) => `${says} ${inWords([...relations[relation]].map(shortName))}`);
