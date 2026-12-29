import { json, request } from "./http";
import type { Survey } from "@/questionnaire/model";

export interface PlanInputs {
  design: string;
  test: string;
  distribution: string;
  effect: number;
  sd: number;
  alpha: number;
  target_power: number;
  dropout: number;
  covariate_correlation: number;
  period_effect: number;
  order_effect: number;
  counterbalanced: boolean;
  /** Participants who complete the study. The server works it out from the
   * protocol's planned number and the dropout, so it is never sent. */
  planned_n: number;
  /** The most complete participants the server looked at. */
  max_n: number;
  /** How many conditions the protocol compares; plans saved before 12-28 are for two. */
  conditions?: number;
  /** The conditions are the combinations of two factors. */
  factors?: boolean;
  /** Each person has only one level of the second factor. */
  split?: boolean;
  /** Two factors only: the effect is how much one of them changes the difference the other one makes. */
  interaction?: boolean;
  /** Two factors only: how many of the three answers share the significance level; plans saved before 12-28 say nothing. */
  answers?: number;
  simulations: number;
  seed: number;
  ordinal_levels: number;
  /** Binary only: the share of the counted answer in the first and the second condition. */
  share_a: number;
  share_b: number;
  measure_id?: string | null;
}
export type PlanRequest = Omit<PlanInputs, "planned_n" | "max_n" | "conditions" | "factors" | "split" | "answers">;
interface Requirement {
  nPerArm: number;
  totalN: number;
  recruitPerArm: number;
  recruitTotal: number;
  power: number;
  ci: [number, number] | null;
}
export interface PlanResult {
  inputs: PlanInputs;
  basis: "assumptions" | "pilot-data";
  method: string;
  effectUnits: string;
  required: Requirement | null;
  /** Why no sample size is reported when the target was reachable; null otherwise. */
  requiredWithheld?: { code: string; message: string; nullRejection?: { power: number } } | null;
  /** Power for the people the protocol plans to recruit: `totalN` of the
   * `recruited` complete. Plans saved before that was told apart have no
   * `recruited`; their number is of people who complete. */
  plannedPower?: { recruited?: number; totalN: number; nPerArm: number; power: number; ci: [number, number] | null } | null;
  curve: {
    totalN: number;
    nPerArm: number;
    power: number;
    ci: [number, number] | null;
  }[];
  sensitivity: { totalN: number; smallestDetectableEffect: number | null }[];
  warnings: string[];
  nullPower?: { power: number; ci: [number, number] } | null;
  planId?: number;
  createdAt?: string;
  stale?: boolean;
  measureId?: string | null;
  protocol?: { protocolHash: string; protocolVersion: number };
  pilot?: {
    participants: number;
    sd: number;
    sdCI: [number, number];
    actionable: boolean;
  } | null;
  before?: PlanResult;
  pilotSensitivity?: { sd: number; required: Requirement | null }[];
}
export interface TypedMeasure {
  id: string;
  construct: string;
  instrument: string;
  fields: string[];
  analysisRecipe: string;
  analysisScale?: "raw" | "log";
  /** Of two possible answers, the one whose share is compared. */
  counted?: string;
}
export interface PlannerProtocol {
  protocolVersion: number;
  participants: { design: string; planned: number; counterbalanced: boolean; groups?: boolean; secondFactor?: string };
  conditions: string[];
  /** Two factors: the two levels of each. The conditions are their combinations. */
  factors?: string[][];
  /** Which of their three answers the conclusion rests on. */
  mainAnswer?: string;
  measures?: (string | TypedMeasure)[];
  /** The measure the conclusion rests on. */
  mainMeasure?: string;
  instruments?: { surveys?: Survey[] };
  analysisPlan: { rq: string; recipes: string[] }[];
  controlConditions?: string[];
  rerunOf?: string;
  /** A declared pre-task covariate; ANCOVA planning needs one. */
  covariate?: unknown;
}
/** What a study that relates its measures can show with the participants it plans: the weakest relation (rho) found four
 *  times in five, how many people a medium one takes, and a medium one's 95% interval. */
export interface RelationPlan {
  tested: number;
  weakest: number | null;
  medium: number;
  needed: number;
  interval: [number, number] | null;
}
export interface SessionDecision {
  pilot: boolean;
  decision: "include" | "exclude" | "undecided";
  reason: string;
  decidedBy: string;
  updatedAt: string;
}
/** Why one session's recording can't be reviewed in full. */
export interface CaptureGap {
  code: "not-ended" | "events-missing" | "capture-off" | "capture-not-reported" | "no-editor-data";
  /** How many events are missing, when their numbers show it. */
  events?: number;
  settings?: string[];
}
export interface AuditResult {
  sessions: {
    sessionId: string;
    participantId: string;
    condition: string;
    status: "no-evidence" | "evidence-of-ai-use" | "cannot-assess";
    counts: Record<string, number>;
    reasons: string[];
    captureComplete: boolean;
    captureGaps?: CaptureGap[];
    decision: SessionDecision | null;
  }[];
  blindSpots: string[];
  accuracy: string;
}
export interface Lineage {
  original: unknown;
  rerun: unknown;
  pooled: false;
  fields: {
    field: string;
    original: unknown;
    rerun: unknown;
    changed: boolean;
  }[];
}
export interface AiAccessWarning {
  code:
    | "ai-access-undeclared"
    | "ai-access-unverifiable"
    | "deviation-without-sensitivity";
  condition: string | null;
  message: string;
  unverifiableRoutes: string[];
  suggestions: string[];
}
export type NonComplianceEstimator =
  | "itt"
  | "exclude-detected"
  | "as-detected";
export type NonComplianceMechanism = "random" | "skill-linked";
export interface NonComplianceInputs {
  effect_d: number;
  n_per_arm: number;
  control_violation: number;
  treatment_nonuse: number;
  mechanism: NonComplianceMechanism;
  sensitivity: number;
  specificity: number;
}
/** A metric is null when every simulated study was refused (`refused`). */
interface NonComplianceMetrics {
  bias: number | null;
  coverage: number | null;
  power: number | null;
  refused: number;
}
export interface NonComplianceResult {
  estimators: Record<NonComplianceEstimator, NonComplianceMetrics>;
  /** Smallest n per arm reaching the target; null when not reached in range. */
  requiredN: { itt: number | null; "exclude-detected": number | null };
}
const path = (id: string) => `/studies/${encodeURIComponent(id)}`;
const post = <T>(url: string, body: unknown) => request<T>(url, json("POST", body));
export const plannerApi = {
  load: (id: string) =>
    request<{
      /** The newest plan of each measure, newest first. */
      plans: PlanResult[];
      /** The answer whose share is compared ("Yes"), for each measure with two possible answers. */
      countedAnswers?: Record<string, string>;
      protocol: PlannerProtocol;
      decisions: Record<string, SessionDecision>;
      aiAccessWarnings: AiAccessWarning[];
      /** Participants until the schedule of conditions and tasks repeats. */
      cycle?: number;
      relations?: RelationPlan | null;
    }>(`${path(id)}/plan`),
  calculate: (id: string, inputs: PlanRequest) =>
    post<PlanResult>(`${path(id)}/plan`, inputs),
  /** Without an SD, nothing is said about the plan before the pilot. */
  pilot: (id: string, inputs: Omit<PlanRequest, "sd"> & { sd?: number }) =>
    post<PlanResult>(`${path(id)}/pilot-variance`, inputs),
  audit: (id: string) => request<AuditResult>(`${path(id)}/control-arm-audit`),
  annotate: (
    id: string,
    session: string,
    body: { pilot?: boolean; decision?: string; reason: string },
  ) =>
    post<SessionDecision>(
      `${path(id)}/sessions/${encodeURIComponent(session)}/annotation`,
      body,
    ),
  lineage: (id: string) => request<Lineage>(`${path(id)}/lineage`),
  noncompliance: (id: string, inputs: NonComplianceInputs) =>
    post<NonComplianceResult>(`${path(id)}/plan/noncompliance`, inputs),
};
