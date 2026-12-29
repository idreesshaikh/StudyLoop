/* A study's pages, in order. One word names each: on its tab, in the address and in the code. */
export const STUDY_TABS = { protocol: "Protocol", literature: "Literature", plan: "Plan", run: "Run", data: "Data" } as const;
export type StudyTab = keyof typeof STUDY_TABS;

/** What links made before 12-25 call them. */
const FORMER = new Map<string | null, StudyTab>([
  ["evidence", "literature"],
  ["library", "literature"],
  ["planning", "plan"],
  ["enrollment", "run"],
]);

export function resolveStudyTab(param: string | null): StudyTab {
  return param && Object.hasOwn(STUDY_TABS, param) ? (param as StudyTab) : (FORMER.get(param) ?? "protocol");
}

/** A link that opens the protocol form on one of its fields. */
export const editProtocol = (field: string) => ({ search: `?tab=protocol&edit=${field}` });
