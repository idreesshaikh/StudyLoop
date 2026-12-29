/* Study data and literature requests. Reads and mutations use the server. Credentials come from api.ts. */

import type { ScheduledSession } from "./api.ts";
import { json, request, saveFile } from "./http.ts";
import type { SimilarStudy } from "./types.ts";

/** Which sessions recorded what one of the protocol's measures needs. */
export interface MeasureCheck {
  outcome: string;
  /** Who records it, when StudyLoop knows. */
  producer?: string;
  status: "observed" | "review" | "incomplete" | "missing" | "not-observed" | "unverified" | "configuration";
  checkedUnits: number;
  observedUnits: number | null;
  pairedParticipants: number | null;
  /** `units` counts the sessions; only the first few are named. */
  issues: { code: string; message: string; action: string; units: number; sessionIds: string[] }[];
}

// ------------------------------------------------------------------- shapes

export interface Paper {
  paperRef: string;
  title: string;
  authors: string[];
  year: number | null;
  venue: string;
  abstract: string;
  doi: string;
  arxivId: string;
  url: string;
  citationCount: number | null;
  hasFullText: boolean;
  links: string[];
  addedAt: string;
}

export interface GraphNode {
  paperRef: string;
  title: string;
  authors?: string[];
  year: number | null;
  abstract?: string;
  citationCount: number | null;
  ingested: boolean;
}

/** A published study that a search found. */
export interface FoundPaper extends Omit<GraphNode, "ingested">, Pick<SimilarStudy, "venue" | "people" | "design"> {}

interface GraphEdge {
  src: string;
  dst: string;
  kind: "references" | "citations" | "recommendations";
}

export interface PaperGraph {
  studyId: string;
  nodes: GraphNode[];
  edges: GraphEdge[];
}

/** Joined event or metric row from a study dataset. */
export interface DatasetRow {
  source: string;
  ts: string;
  sessionId: string;
  participantId: string;
  condition: string;
  taskId?: string;
  schemaVersion?: number;
  type: string;
  seq: number | null;
  flags: string[];
  payload: Record<string, unknown>;
  pilot?: boolean;
  inclusionDecision?: string;
}

/** One session the middleware has heard from inside the live window. */
export interface LiveSession {
  sessionId: string;
  participantId: string;
  condition: string;
  taskId: string;
  taskTitle: string;
  blockIndex: number | null;
  blocksTotal: number | null;
  /** The session finished; what still arrives is its last data. */
  ended: boolean;
  eventsInWindow: number;
  lastEventType: string;
  lastReceivedAt: string;
  lastSeq: number;
  /** Events received per bucket, oldest first  -  the sparkline. */
  rate: number[];
  missingEvents: number;
}

interface LiveDoc {
  now: string;
  windowSeconds: number;
  bucketSeconds: number;
  sessions: LiveSession[];
}

/** The test the protocol's analysis plan runs for one question. */
export interface PlannedTest {
  rq: string;
  question: string;
  recipe: string;
  outcomes: string[];
  /** The outcome the conclusion rests on, if it is one of these. */
  main: string;
  test: string;
  effect: string;
  interval: string;
  /** "None", or how the p-values of several comparisons are corrected. */
  correction: string;
}

/** What one planned test found: a row of the report's results.csv, empty where it has nothing. */
export interface TestResult {
  rq: string;
  recipe: string;
  measure: string;
  /** Empty when no test ran; `note` says why. */
  test: string;
  /** "Higher in With a figure by 1.9 minutes (95% interval 0.8 to 3.1)". */
  finding: string;
  p_value: string;
  /** Set for a pair of several conditions, whose `p_value` is corrected for their number. */
  p_unadjusted: string;
  effect_name: string;
  effect: string;
  people: string;
  order_adjusted_p_value: string;
  note: string;
}

/** What an imported file added: one StudyCode session's events, or the sessions StudyGaze exported. */
export type ImportedRecording =
  | { kind: "studycode"; sessionId: string; participantId: string; added: number; alreadyHere: number; unreadableLines: number }
  | {
      kind: "studygaze";
      added: string[];
      updated: string[];
      alreadyHere: string[];
      leftOut: { session: string; reason: string }[];
    };

export interface SessionStatus {
  sessionId: string;
  participantId: string;
  condition: string;
  taskId?: string;
  /** The task's name in the protocol; empty when the protocol no longer has it. */
  taskTitle?: string;
  events: number;
  /** When it began, on the participant's computer; null for metrics alone. */
  startedAt: string | null;
  /** Whether it finished. */
  ended: boolean;
  metricRows: number;
  /** Set for a session StudyGaze recorded; StudyCode's sessions have none. */
  recorder?: "studygaze";
  /** What StudyGaze measured in it; null for what it had no data for. */
  recorded?: { place?: string | null } & Record<
    "durationMinutes" | "gazeLossPct" | "maxDataLossPct" | "calibrationAccuracyDeg" | "validationAccuracyDeg" | "maxAccuracyDeg" | "fixations" | "fixationMedianMs" | "aiPrompts",
    number | null
  >;
  /** The planned measures it should have a value for and has none, by their construct. */
  withoutValue?: string[];
  /** Attention checks that were wrong or left out; absent where none were asked. */
  checksMissed?: number;
  /** How long its task is planned to take. */
  taskMinutes?: number | null;
  sourceCounts?: Record<string, number>;
  flaggedEvents: number;
  flagKinds: string[];
  missingEvents: number;
  lastReceivedAt: string | null;
}

interface ProducerStatus {
  source: string;
  state:
    | "enabled"
    | "disabled"
    | "external-required"
    | "unsupported"
    | "unavailable";
  configured: boolean;
  reason: string;
  executor: string;
  capabilities: Record<
    string,
    { state: string; available: boolean; reason: string }
  >;
  adapter?: string;
}

export interface StudyStatusDoc {
  studyId: string;
  generatedAt: string;
  conditions: string[];
  plannedParticipants: number;
  plannedSessionsPerParticipant: number;
  /** The groups people belong to already: the researcher states each participant's. Empty where nobody does. */
  existingGroups?: string[];
  /** Participants join with a link. When false, StudyGaze records them, and its exports bring them along. */
  givesLinks?: boolean;
  /** The planned participants StudyGaze hasn't recorded yet; empty where they join with a link. */
  stillToCome?: { participantId: string; schedule: ScheduledSession[] }[];
  sessions: SessionStatus[];
  researchQuestions: { id: string; recipes: string[]; recipeRuns: string[] }[];
  producers: Record<string, ProducerStatus>;
  requiredProducers: string[];
  /** True only for the seeded example study, whose sessions are all simulated. */
  syntheticExample?: boolean;
}

// ------------------------------------------------------------------- transport

const req = request;
const post = <T>(path: string, body: unknown) => request<T>(path, json("POST", body));

const enc = encodeURIComponent;

export const studyApi = {
  papers: (study: string) =>
    (() => req<Paper[]>(`/studies/${enc(study)}/papers`))(),
  /** Published studies about these words, and how many the library has to search. */
  findPapers: (study: string, words: string) =>
    req<{ library: number; papers: (FoundPaper & { ref: string })[] }>(`/studies/${enc(study)}/papers/found?q=${enc(words.slice(0, 300))}`)
      .then(({ library, papers }) => ({ library, papers: papers.map((paper): FoundPaper => ({ ...paper, paperRef: paper.ref })) })),
  papersGraph: (study: string) =>
    (() => req<PaperGraph>(`/studies/${enc(study)}/papers/graph`))(),
  ingestPaper: (study: string, id: { arxivId?: string; doi?: string }) =>
    post<{
      paperRef: string;
      title: string;
      edges: number;
      edgesPending?: boolean;
    }>(`/studies/${enc(study)}/papers`, id),
  deletePaper: (study: string, ref: string) =>
    req<{ deleted: string }>(`/studies/${enc(study)}/papers/${enc(ref)}`, {
      method: "DELETE",
    }),
  /** Adds a paper the server already knows, from the literature library or beside a paper
   * of the study, without asking Semantic Scholar again. */
  addPaperFromGraph: (study: string, ref: string) =>
    post<{
      studyId: string;
      paperRef: string;
      title: string;
      edges: number;
      edgesPending: boolean;
    }>(`/studies/${enc(study)}/papers/from-graph`, { ref }),
  setPaperLinks: (study: string, ref: string, targets: string[]) =>
    req<{ paperRef: string; links: string[] }>(
      `/studies/${enc(study)}/papers/${enc(ref)}/links`,
      json("PUT", { targets }),
    ),
  /** Adds the events of a participant's own StudyCode file that never arrived; events already here are left as they are. */
  importRecording: async (study: string, file: File) => {
    const body = new FormData();
    body.append("file", file);
    return req<ImportedRecording>(
      `/studies/${enc(study)}/recordings`,
      { method: "POST", body },
    );
  },
  uploadPaperPdf: async (study: string, file: File) => {
    const body = new FormData();
    body.append("file", file);
    return req<{ paperRef: string; edgesPending: boolean }>(`/studies/${enc(study)}/papers/upload`, { method: "POST", body });
  },
  /** One of the study's exports, as a file. */
  download: (study: string, what: string) => saveFile(`/studies/${enc(study)}/${what}`),
  /** The study's events of these types, and every metric row. */
  dataset: (study: string, types: string[]) =>
    req<{ rows: DatasetRow[] }>(`/studies/${enc(study)}/dataset?types=${types.map(enc).join(",")}`),
  outcomeChecks: (study: string) => req<{ outcomes: MeasureCheck[] }>(`/studies/${enc(study)}/outcome-checks`),
  /** Sessions the server has heard from recently (FR-DASH-3). A failure is
   * thrown, never reported as "nobody is running". */
  live: (study: string, windowSeconds = 300) =>
    req<LiveDoc>(`/studies/${enc(study)}/live?windowSeconds=${windowSeconds}`),

  analysisPlan: (study: string) => req<PlannedTest[]>(`/studies/${enc(study)}/analysis-plan`),
  results: (study: string) => req<TestResult[]>(`/studies/${enc(study)}/results`),
  status: (study: string) => req<StudyStatusDoc>(`/studies/${enc(study)}/status`),
  /** Recorded protocol for readers, without compilation or a database write. */
  protocol: (study: string) =>
    req<{ document?: Record<string, unknown> }>(`/studies/${enc(study)}/protocol`).then((r) => r.document ?? null),

  /** Every event in a session. Server pages cap at 50 000, so a long working
   *  day's session is fetched in full rather than stopping at the first page. */
  sessionEvents: async (_studyId: string, sessionId: string) => {
    const pageSize = 50_000;
    const all: import("./timeline").EventRow[] = [];
    let offset = 0;
    for (;;) {
      const page = await req<import("./timeline").EventRow[]>(
        `/sessions/${enc(sessionId)}/events?limit=${pageSize}&offset=${offset}`,
      );
      all.push(...page);
      if (page.length < pageSize) break;
      offset += page.length;
      if (offset >= 5_000_000) break;
    }
    return all;
  },
};
