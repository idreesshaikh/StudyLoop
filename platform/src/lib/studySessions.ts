/* A study's sessions in the order participants meet them: the planned ones,
 * and the recording each has. Pure, no React. */
import type { EnrollmentTokenView, ScheduledSession } from "./api.ts";
import type { SessionStatus } from "./studyApi.ts";
import { conditionLabel, upperFirst } from "./uiText.ts";

export interface StudySession {
  /** Unique in the study, and stable while a planned session turns into a recorded one. */
  key: string;
  participantId: string;
  link?: EnrollmentTokenView;
  pilot: boolean;
  /** 1 for the participant's first session. */
  position: number;
  /** The participant has other sessions too. */
  several: boolean;
  condition: string;
  task: string;
  /** "gone": the link was revoked or ran out before this session. "deleted": all of the participant's data was. */
  state: "planned" | "gone" | "running" | "recorded" | "deleted";
  session?: SessionStatus;
  /** What is worth a look in the recording, in a few words; empty when nothing is. */
  problem: string;
  /** The researcher left this session out of the analysis. */
  excluded: boolean;
}

interface StudySessions {
  /** In natural order of participants (P2 before P10), the pilots last. */
  rows: StudySession[];
  /** Counts of the study itself, without its pilots. */
  recorded: number;
  total: number;
  /** Pilots included, in both: a pilot with a problem is worth a look too. */
  excluded: number;
  attention: StudySession[];
}

/** Whether a participant who stands here is still expected or recorded. */
const counts = ({ state }: StudySession) => state !== "gone" && state !== "deleted";
const natural = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });
const startOf = (session: SessionStatus) => (session.startedAt && Date.parse(session.startedAt)) || Infinity;

export function studySessions({
  links = [],
  stillToCome = [],
  sessions,
  plannedParticipants = 0,
  sessionsEach = 1,
  isRunning,
  problemOf = () => "",
  isExcluded = () => false,
}: {
  links?: EnrollmentTokenView[];
  /** Planned participants nobody has added or recorded yet, where their schedule is known all the same. */
  stillToCome?: { participantId: string; schedule: ScheduledSession[] }[];
  sessions: SessionStatus[];
  plannedParticipants?: number;
  sessionsEach?: number;
  isRunning: (session: SessionStatus) => boolean;
  problemOf?: (session: SessionStatus) => string;
  isExcluded?: (session: SessionStatus) => boolean;
}): StudySessions {
  const recordings = new Map<string, SessionStatus[]>();
  for (const session of sessions)
    if (session.participantId) recordings.set(session.participantId, [...(recordings.get(session.participantId) ?? []), session]);
  /* A participant whose link was replaced by a newer one is listed once. */
  const linkOf = new Map<string, EnrollmentTokenView>();
  for (const link of links) {
    const other = linkOf.get(link.participantId);
    if (!other || other.status === "revoked" || other.status === "expired") linkOf.set(link.participantId, link);
  }

  const rowsOf = (participantId: string, planned?: ScheduledSession[]) => {
    const link = linkOf.get(participantId);
    if (link?.dataDeletedAt)
      return [{ key: `${participantId}/1`, participantId, link, pilot: Boolean(link.pilot), position: 1, several: false, condition: "", task: "", state: "deleted", problem: "", excluded: false } satisfies StudySession];
    const waiting = (recordings.get(participantId) ?? []).sort(
      (a, b) => startOf(a) - startOf(b) || natural.compare(a.sessionId, b.sessionId),
    );
    const schedule = planned ?? link?.schedule ?? (link ? [{ condition: link.condition, taskId: "", task: "" }] : []);
    const take = (fits: (session: SessionStatus) => boolean) => {
      const at = waiting.findIndex(fits);
      return at < 0 ? undefined : waiting.splice(at, 1)[0];
    };
    // Each place takes the recording of its own task, then the earliest one left under its condition.
    const own = schedule.map(({ condition, taskId }) => take((s) => s.condition === condition && s.taskId === taskId));
    const places = schedule.map(({ condition, task }, i): [string, string, SessionStatus?] => [
      condition, task, own[i] ?? take((s) => s.condition === condition),
    ]);
    // Recordings the schedule doesn't expect come after it; none is dropped.
    for (const session of waiting) places.push([session.condition, "", session]);
    const gone = link?.status === "revoked" || link?.status === "expired";
    return places.map(([condition, task, session], index): StudySession => ({
      key: `${participantId}/${index + 1}`,
      participantId,
      link,
      pilot: Boolean(link?.pilot),
      position: index + 1,
      several: places.length > 1,
      condition,
      task: session?.taskTitle || task,
      state: !session ? (gone ? "gone" : "planned") : isRunning(session) ? "running" : "recorded",
      session,
      problem: session ? problemOf(session) : "",
      excluded: Boolean(session && isExcluded(session)),
    }));
  };
  const here = new Set([...linkOf.keys(), ...recordings.keys()]);
  const rows = [...here].flatMap((participantId) => rowsOf(participantId));
  const missing = plannedParticipants - new Set(rows.filter((row) => !row.pilot && counts(row)).map((row) => row.participantId)).size;
  for (const { participantId, schedule } of stillToCome.filter((one) => !here.has(one.participantId)).slice(0, Math.max(0, missing)))
    rows.push(...rowsOf(participantId, schedule));
  rows.sort((a, b) => natural.compare(a.participantId, b.participantId));

  const own = rows.filter((row) => !row.pilot);
  const expected = own.filter(counts);
  const open = Math.max(0, plannedParticipants - new Set(expected.map((row) => row.participantId)).size);
  return {
    rows: [...own, ...rows.filter((row) => row.pilot)],
    recorded: own.filter((row) => row.state === "recorded").length,
    total: expected.length + open * Math.max(1, sessionsEach),
    excluded: rows.filter((row) => row.excluded).length,
    attention: rows.filter((row) => row.problem),
  };
}

/** What to open first: a problem, then a running session, then the next one to run. */
export const firstToLookAt = ({ rows, attention }: StudySessions): StudySession | undefined =>
  attention[0] ?? rows.find((row) => row.state === "running") ?? rows.find((row) => row.state === "planned") ?? rows.at(-1);

/** What stands where a recorded session has its date. */
export const STATE_WORDS = { planned: "not recorded yet", gone: "won’t be recorded", deleted: "data deleted", running: "running", recorded: "" };

/** Facts in one line, as a sentence begins. */
export const line = (...facts: (string | false | null | undefined)[]) => upperFirst(facts.filter(Boolean).join(", "));

/** The session's condition; nothing while a planned one has none yet. */
export const conditionWords = ({ condition, session }: StudySession) => condition || session ? conditionLabel(condition) : "";

/** Whether every word of a search is somewhere in what the row says. */
export function matchesSearch(row: StudySession, query: string): boolean {
  const said = [
    row.participantId, `session ${row.position}`, conditionWords(row), STATE_WORDS[row.state] || "recorded", row.task, row.session?.recorded?.place,
    row.pilot && "pilot", row.excluded && "excluded", row.problem && `needs a look ${row.problem}`,
  ].join(" ").toLowerCase();
  return query.toLowerCase().split(/\s+/).every((word) => said.includes(word));
}
