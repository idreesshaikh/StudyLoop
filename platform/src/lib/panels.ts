/* Remember the panel beside the chat, per study. */

export type RailId = "protocol" | "similar";

const railKey = (studyId: string) => `studyloop.rail.${studyId}`;

export function readRail(studyId: string): RailId {
  try {
    return localStorage.getItem(railKey(studyId)) === "similar" ? "similar" : "protocol";
  } catch {
    return "protocol";
  }
}

export function writeRail(studyId: string, rail: RailId): void {
  try {
    localStorage.setItem(railKey(studyId), rail);
  } catch {
    /* Storage denied: the choice holds until the page is left. */
  }
}
