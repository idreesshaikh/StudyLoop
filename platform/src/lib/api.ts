import { request, text } from "./http.ts";
import type { StudyWorkspace } from "./workspaceSetting.ts";

/** Typed HTTP client for studies and enrollment. */

export interface StudySummary {
  id: string;
  /** The study's name as the researcher gave it; "" when the server has none. */
  name?: string;
  hasProtocol: boolean;
  /** Where the draft stands against the applied protocol: `changed` means it
   * was edited after it was last applied. */
  draftState?: "none" | "draft" | "applied" | "changed";
  /** When anything in the study last changed (UTC). */
  updatedAt?: string | null;
}

export interface EnrollmentTokenCaptureConfig {
  captureConfigVersion: string;
  enabledInstruments: { name: string; enabled: boolean }[];
  producerStates?: Record<string, string>;
  privacyPolicy?: Record<string, unknown>;
}

export interface ToggleCatalogEntry {
  instrument: string;
  leg?: string;
  path: string[];
  label: string;
  description: string;
  grounding: { ref?: string; source?: string; unsourced?: boolean };
  currentValue: unknown;
}

interface ToggleResult {
  applied: boolean;
  error?: string;
}

/** One place in a participant's schedule; empty where nobody can know yet what it holds. */
export interface ScheduledSession {
  condition: string;
  taskId: string;
  task: string;
}

export interface EnrollmentTokenView {
  id: string;
  participantId: string;
  condition: string;
  /** Every condition in the order this participant meets them; one entry when
   * groups are separate. */
  conditionOrder?: string[];
  /** Their sessions in order: one task in one condition each. */
  schedule?: ScheduledSession[];
  grain: Grain;
  /** Tries the study out: no place in the order, and left out of the analysis. */
  pilot?: boolean;
  /** `expired` is an unredeemed link past its 30-day window; it still lists
   *  in the roster but cannot be paired. */
  status: "unredeemed" | "paired" | "streaming" | "revoked" | "expired";
  /** When everything recorded about this participant was deleted. */
  dataDeletedAt?: string | null;
  /** Present only right after minting  -  the participant's one-paste link. */
  connectionString?: string | null;
  /** The capture config the IDE will run under (FR-DASH-10 pre-flight
   * visibility); null for an agent-participant study with no overlay. */
  captureConfig?: EnrollmentTokenCaptureConfig | null;
  /** Settings of its own that an older link was created with. */
  captureOverrides?: { toggles: { instrument: string; path: string[]; value: unknown }[] } | null;
}

type Grain = "participant" | "session";

const at = (studyId: string, path = "") => `/studies/${encodeURIComponent(studyId)}${path}`;

function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  const isForm = body instanceof FormData;
  return request<T>(path, {
    method,
    ...(method === "GET" && path === "/studies" ? { cache: "no-store" } : {}),
    ...(body && !isForm ? { headers: { "content-type": "application/json" } } : {}),
    body: isForm ? body : body ? JSON.stringify(body) : undefined,
  });
}

/* The folder participants' links open: a path on their computer, or an uploaded archive. */
const putWorkspace = (studyId: string, key: "path" | "file", value: string | File) => {
  const form = new FormData();
  form.set(key, value);
  return call<StudyWorkspace>("PUT", at(studyId, "/workspace"), form);
};

export const api = {
  listStudies: () => call<StudySummary[]>("GET", "/studies"),
  studySummary: (studyId: string) => call<StudySummary>("GET", at(studyId, "/summary")),
  createStudy: (name: string, protocol?: Record<string, unknown>) =>
    call<{ id: string }>("POST", "/studies", { name, protocol }),
  /** Start from another study's exported file. An empty name keeps the file's. */
  createStudyFromFile: (name: string, studyFile: string) =>
    call<{ id: string }>("POST", "/studies", { name, studyFile }),
  /** The same protocol under another name, without participants or data. */
  duplicateStudy: async (studyId: string, name: string) => api.createStudyFromFile(name, await text(at(studyId, "/study-file"))),
  renameStudy: (studyId: string, name: string) => call<StudySummary>("PATCH", at(studyId), { name }),
  deleteStudy: (studyId: string) => call<void>("DELETE", at(studyId)),

  /** `condition` is the group these participants belong to, where the study compares existing ones. */
  mintEnrollmentTokens: (studyId: string, count: number, grain: Grain, pilot = false, condition?: string) =>
    call<EnrollmentTokenView[]>("POST", at(studyId, "/enrollment/tokens"), { count, grain, pilot, condition }),
  listEnrollmentTokens: (studyId: string) =>
    call<EnrollmentTokenView[]>("GET", at(studyId, "/enrollment/tokens")),
  revokeEnrollmentToken: (studyId: string, tokenId: string) =>
    call<void>("DELETE", at(studyId, `/enrollment/tokens/${tokenId}`)),
  /** Delete everything recorded about a participant who withdrew. */
  deleteParticipantData: (studyId: string, participantId: string) =>
    call<void>("DELETE", at(studyId, `/participants/${encodeURIComponent(participantId)}/data`)),
  /** Revoke a dropped participant's link and give a new participant their place in the order. */
  replaceParticipant: async (studyId: string, { id, grain }: Pick<EnrollmentTokenView, "id" | "grain">) => {
    const [link] = await call<EnrollmentTokenView[]>("POST", at(studyId, "/enrollment/tokens"), {
      count: 1,
      grain,
      replaces: id,
    });
    return link!;
  },

  toggleCatalog: (studyId: string) => call<ToggleCatalogEntry[]>("GET", at(studyId, "/enrollment/toggles/catalog")),
  applyToggle: (studyId: string, body: { instrument: string; path: string[]; value: unknown; rationale: string }) =>
    call<ToggleResult>("POST", at(studyId, "/enrollment/toggles"), body),

  getWorkspace: (studyId: string) => call<StudyWorkspace>("GET", at(studyId, "/workspace")),
  setWorkspacePath: (studyId: string, path: string) => putWorkspace(studyId, "path", path),
  uploadWorkspaceZip: (studyId: string, file: File) => putWorkspace(studyId, "file", file),
  clearWorkspace: (studyId: string) => call<StudyWorkspace>("DELETE", at(studyId, "/workspace")),
};
