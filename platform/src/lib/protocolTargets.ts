import { conditionName, measureLabel } from "@/lib/uiText";

/* What a paper can be linked to in the protocol, by the words the researcher
 * wrote. A link stores the element's own key, as the protocol's `literature`
 * section does: a research question's id ("RQ-1"), a condition's name, or a
 * measure's id (its construct when it has no id). */

interface LinkTarget {
  value: string;
  label: string;
}

export interface LinkGroup {
  key: "questions" | "conditions" | "measures";
  title: string;
  targets: LinkTarget[];
}

const text = (value: unknown) => (typeof value === "string" ? value.trim() : "");
const list = (value: unknown) => (Array.isArray(value) ? value : []);
const record = (value: unknown) =>
  value && typeof value === "object" ? (value as Record<string, unknown>) : {};

/** The protocol's research questions, conditions and measures, each once. */
export function protocolLinkGroups(protocol: Record<string, unknown> | null): LinkGroup[] {
  if (!protocol) return [];
  const seen = new Set<string>();
  const keep = (targets: LinkTarget[]) =>
    targets.filter(({ value }) => value && !seen.has(value) && Boolean(seen.add(value)));

  const questions = keep(
    list(protocol.researchQuestions).map((entry) => {
      const question = record(entry);
      return { value: text(question.id), label: text(question.text) || text(question.id) };
    }),
  );
  const conditions = keep(
    list(protocol.conditions).map((entry) => ({ value: text(entry), label: conditionName(text(entry)) })),
  );
  const measures = keep(
    list(protocol.measures).map((entry) => {
      if (typeof entry === "string") return { value: entry.trim(), label: measureLabel(entry) };
      const measure = record(entry);
      const construct = text(measure.construct);
      return { value: text(measure.id) || construct, label: measureLabel(construct || text(measure.id)) };
    }),
  );
  return [
    { key: "questions" as const, title: "Research questions", targets: questions },
    { key: "conditions" as const, title: "Conditions", targets: conditions },
    { key: "measures" as const, title: "Measures", targets: measures },
  ].filter((group) => group.targets.length > 0);
}

/** The papers the protocol cites, whether or not the study holds them. */
export const citedPapers = (protocol: Record<string, unknown> | null) =>
  list(protocol?.literature).map((entry) => text(record(entry).paperRef)).filter(Boolean);

/** Stored links the protocol no longer names. They are kept, never dropped. */
export function unknownLinks(links: string[], groups: LinkGroup[]): string[] {
  const known = new Set(groups.flatMap((group) => group.targets.map((target) => target.value)));
  return links.filter((link) => !known.has(link));
}

/** A stored link in words: the element's text, or the stored key itself. */
export function linkLabel(link: string, groups: LinkGroup[]): string {
  for (const group of groups) {
    const target = group.targets.find((entry) => entry.value === link);
    if (target) return target.label;
  }
  return link;
}
