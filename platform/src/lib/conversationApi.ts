import type { Survey } from "../questionnaire/model.ts";
import type { SimilarStudy, Turn, TurnQuestion } from "./types.ts";
import { ApiError, json, request as req, send } from "./http.ts";
import { shouldResendAfterStreamFailure } from "./streamRecovery.ts";

/** What the assistant is doing until its first words arrive. */
export type Stage = "reading" | "planning" | "writing";

/** The assistant's questions, keeping only well-formed ones. */
function mapQuestions(raw: unknown): TurnQuestion[] {
  if (!Array.isArray(raw)) return [];
  return raw.flatMap((item) => {
    const q = (item ?? {}) as Record<string, unknown>;
    const ask = typeof q.ask === "string" ? q.ask : "";
    const options = Array.isArray(q.options)
      ? q.options.filter((o): o is string => typeof o === "string" && o.length > 0)
      : [];
    return ask || options.length ? [{ ask, options }] : [];
  });
}

export function newRequestId(): string {
  return (
    globalThis.crypto?.randomUUID?.() ??
    `conversation-${Date.now()}-${Math.random().toString(36).slice(2)}`
  );
}

const post = <T>(path: string, body: unknown, signal?: AbortSignal) =>
  req<T>(path, json("POST", body, signal));

const SOURCES = ["llm", "scripted"] as const;

function mapTurn(raw: Record<string, unknown>): Turn {
  // A change without words only kept a note for the assistant.
  const change = ((raw.moves as Record<string, unknown>[]) ?? []).find((move) => move.kind === "set-plan" && move.proposal);
  return {
    turnId: String(raw.turnId ?? ""),
    role: raw.role === "researcher" ? "researcher" : "platform",
    text: String(raw.text ?? ""),
    source: SOURCES.find((source) => source === raw.source),
    questions: mapQuestions(raw.questions),
    similar: (raw.recommendations as SimilarStudy[]) ?? [],
    change: change && { moveId: String(change.moveId), text: String(change.proposal), undone: change.status !== "accepted" },
  };
}

/** The message and its reply, as the server stored them. */
const mapReply = (reply: Record<string, unknown>, text: string): Turn[] => [
  { turnId: String(reply.researcherTurnId), role: "researcher", text, questions: [], similar: [] },
  mapTurn(reply),
];

export interface CompileResult {
  compilationId: string;
  valid: boolean;
  errors: string[];
  unresolved: string[];
  /** Compiler notes that block nothing, such as a template that was skipped. */
  warnings: string[];
  /** What stands between this plan and its answer, the most serious first. */
  threats: string[];
  /** The plan's parts the assistant chose, each with its reason. */
  suggested: Record<string, string>;
  yaml: string;
  /** The same protocol as data. */
  protocol: Record<string, unknown>;
  /** The tasks that still say what to write. */
  unwritten: string[];
}

/** The protocol fields a researcher can enter directly (server: QuickProtocolIn). */
export interface ManualProtocolFields {
  title: string;
  researchQuestions: string[];
  design: "within-subjects" | "between-subjects";
  conditions: string[];
  /** The two levels of each of two factors, when the conditions are their combinations. */
  factors?: string[][];
  /** Each person has only one level of the second factor; null when everyone does all four. */
  secondFactor?: "between-subjects" | null;
  /** With two factors, the answer the conclusion rests on: "interaction", "first", "second" or "all". */
  mainAnswer?: string | null;
  participantDescription: string;
  plannedParticipants: number;
  taskDescription: string;
  taskEdits?: {
    id?: string;
    title: string;
    description: string;
    minutes: number | null;
    materials: string;
    version: string;
    /** The questionnaires asked with this task and not with every one, by their ID. */
    questionnaires?: string[];
  }[];
  additionalTaskDescription?: string;
  additionalTaskMinutes?: number | null;
  sessionMinutes: number;
  measures: string[];
  measureIds?: string[];
  existingMeasureIds?: string[];
  typedMeasures?: boolean;
  /** The question each measure answers: its place in the list, by the measure's id. */
  measureQuestions?: Record<string, number>;
  /** The measure the conclusion rests on: its id, or the name of a result the researcher enters. Empty: none. */
  mainMeasure?: string;
  /** With one condition: whether each other measure is related to the main one. */
  relate?: boolean;
  counterbalanced: boolean;
  /** Tasks per person under each condition; null for the design's default. */
  tasksPerCondition?: number | null;
  /** The conditions, or the second factor's levels, are groups people belong to already, so nobody is assigned one. */
  groups?: boolean;
  /** Everything participants are asked. */
  questionnaires?: Survey[];
  /** What the researcher enters about each session in StudyGaze; 1 as the highest number asks for yes or no. */
  results?: { name: string; highest: number }[];
  areas?: string[];
  /** What StudyGaze records; empty for nothing. */
  recorders?: string[];
  /** Whether participants work with StudyCode, which also shows the questionnaires. */
  studyCode?: boolean;
  /** The approval's number, or where it stands; empty when none is stated. */
  ethicsRef?: string;
  /** Where the study runs, one entry for each place. */
  places?: string[];
  /** What isn't the same in the conditions; empty when it isn't written down. */
  conditionsDiffer?: string;
  /** For each condition, the name its field held when the form opened, or null
   * for a new one, so renaming or swapping never loses what belongs to it. */
  conditionsFrom?: (string | null)[];
  /** For each research question, the id it had when the form opened, or null
   * for a new one, so a reworded question keeps its analysis. */
  questionsFrom?: (string | null)[];
  /** The conditions in which participants work without AI. */
  controlConditions?: string[];
  /** The AI rules, by condition name; null when the study has none. */
  aiAccess?: {
    conditions: Record<string, { allowedTools: string[]; enforcement: string[]; verification: string[] }>;
    deviationStrategy: string;
    sensitivityAnalysis?: boolean;
  } | null;
  /** The draft this form was opened on. The server answers 409 when it has
   * been replaced since. */
  baseCompilationId?: string | null;
}

export interface MeasureChoice {
  id: string;
  construct: string;
  description: string;
  instrument: string;
  /** StudyGaze recorders the measure is computed from. */
  recorders?: string[];
  /** Any of these does instead. */
  orRecorders?: string[];
  fields: string[];
  aliases: string[];
  recipeByDesign: Record<ManualProtocolFields["design"], string | null>;
  designCompatible?: boolean;
}

let measures: MeasureChoice[] = [];
let measuresAsked: Promise<MeasureChoice[]> | null = null;

export const conversationApi = {
  /** Every measure StudyLoop knows. They are the same for every study, so one answer lasts. */
  measureCatalog(): Promise<MeasureChoice[]> {
    measuresAsked ??= req<{ measures: MeasureChoice[] }>("/measure-catalog").then(
      (catalog) => (measures = catalog.measures),
      (error) => {
        measuresAsked = null;
        throw error;
      },
    );
    return measuresAsked;
  },
  /** The measures as far as they are here: none until the first answer. */
  measuresKnown: () => measures,

  measureSuggestions(studyId: string, text: string, design: ManualProtocolFields["design"], signal?: AbortSignal) {
    return req<{ suggestions: MeasureChoice[]; abstain: boolean }>(
      `/studies/${encodeURIComponent(studyId)}/measure-suggestions`,
      json("POST", { text, design }, signal),
    );
  },

  async get(studyId: string): Promise<{ turns: Turn[]; assistantAvailable: boolean }> {
    const data = await req<{
      turns: Record<string, unknown>[];
      /** False when the server has no language model to reply with. */
      assistantAvailable?: boolean;
    }>(`/studies/${encodeURIComponent(studyId)}/conversation`);
    return { turns: data.turns.map(mapTurn), assistantAvailable: data.assistantAvailable ?? true };
  },

  /** Sends a message and resolves to it and its reply, as stored. Until then `onStage`
   * says what the assistant is doing and `onText` hands over the reply as it is written.
   * Aborting `signal` stops the reply; a stopped message is never sent again by itself. */
  async sendTurn(
    studyId: string,
    text: string,
    { requestId, signal, onStage, onText }: {
      requestId: string;
      signal?: AbortSignal;
      onStage?: (stage: Stage) => void;
      onText?: (fragment: string) => void;
    },
  ): Promise<Turn[]> {
    const path = `/studies/${encodeURIComponent(studyId)}/conversation/turns`;
    const body = { text, author: "You", requestId };
    let eventsReceived = 0;
    try {
      const res = await send(`${path}/stream`, {
        ...json("POST", body, signal),
        headers: { "content-type": "application/json", accept: "text/event-stream" },
      });
      if (!res.body) throw new Error("stream unavailable");

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      try {
        for (;;) {
          const { value, done: finished } = await reader.read();
          if (finished) throw new Error("stream ended without a turn");
          buffer += decoder.decode(value, { stream: true });
          // Keep the partial frame for the next read, including a split CRLF.
          const frames = buffer.split(/\r?\n\r?\n/);
          buffer = frames.pop() ?? "";
          for (const frame of frames) {
            const event = /^event: (.+)$/m.exec(frame)?.[1];
            const raw = /^data: (.*)$/m.exec(frame)?.[1];
            if (!event || raw == null) continue;
            const payload = JSON.parse(raw);
            eventsReceived += 1;
            if (event === "stage") onStage?.(payload.text);
            else if (event === "token") onText?.(String(payload.text ?? ""));
            else if (event === "done") return mapReply(payload, text);
            else if (event === "error") throw new ApiError(payload.status ?? 500, String(payload.detail));
          }
        }
      } finally {
        // The final event already contains the saved turn. Don't wait for EOF.
        void reader.cancel().catch(() => {});
      }
    } catch (error) {
      // Validation, permissions and rate limits apply to both endpoints.
      // Only a missing streaming endpoint warrants a compatibility fallback.
      if (error instanceof ApiError && ![404, 405, 501].includes(error.status)) throw error;
      // Otherwise the reply may already be saved, so the failure is shown instead.
      if (!shouldResendAfterStreamFailure({ aborted: signal?.aborted ?? false, eventsReceived })) throw error;
      return mapReply(await post(path, body, signal), text);
    }
  },

  /** Undoes a change to the plan, or makes it again. */
  setUndone(studyId: string, moveId: string, undone: boolean) {
    return post<unknown>(
      `/studies/${encodeURIComponent(studyId)}/conversation/moves/${encodeURIComponent(moveId)}/decision`,
      { status: undone ? "rejected" : "accepted" },
    );
  },

  /** The draft as it stands. */
  compile(studyId: string): Promise<CompileResult> {
    return post<CompileResult>(`/studies/${encodeURIComponent(studyId)}/conversation/compile`, {});
  },

  enterProtocol(
    studyId: string,
    fields: ManualProtocolFields,
  ): Promise<CompileResult> {
    return post<CompileResult>(
      `/studies/${encodeURIComponent(studyId)}/quick-protocol`,
      fields,
    );
  },

  approve(studyId: string, compilationId: string, rationale = "") {
    return post<{ applied: boolean }>(
      `/studies/${encodeURIComponent(studyId)}/conversation/approve`,
      { compilationId, rationale, approvedBy: "Researcher" },
    );
  },
};
