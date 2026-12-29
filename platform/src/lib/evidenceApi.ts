import { json, request } from "./http";

export interface EvidenceContext {
  query: string;
  population: string;
  task: string;
  construct: string;
  producers: string[];
  instruments: string[];
  confirmedRelationIds: string[];
}

export interface EvidenceSource {
  id: string;
  kind: string;
  claim: string;
  claimType?: "reported-fact" | "interpretation" | "recommendation";
  evidenceQuality?: "unknown" | "limited" | "moderate" | "strong";
  review: { status: string; reviewers: string[]; notes?: string | null };
  applicability: { context: string; status: string };
  passage: { location: string; text: string };
  publication: { title: string; source: string; version: string | null };
}

export interface EvidenceCandidate {
  id: string;
  designFamily: string | null;
  status: "compatible" | "conditional" | "incompatible" | "insufficient-evidence";
  reasons: string[];
  missingFacts: string[];
  /** What the researcher has yet to say about their study. */
  unanswered: string[];
  constraints: string[];
  sources: EvidenceSource[];
  study: {
    id: string;
    population: string | null;
    tasks: string[] | null;
    constructs: string[];
    limitations: string[] | null;
    analysisAssumptions: string[] | null;
    measures: { id: string; definition: string | null; instrument: string | null; datasetFields: string[] | null; analysisRecipe: string | null }[];
    captureRequirements: { measureId: string; producer: string | null }[];
  };
}

interface EvidenceMap {
  digest: string | null;
  document: { mapId: string; mapVersion: string; description: string; studies?: EvidenceCandidate["study"][] } | null;
}

const path = (id: string) => `/studies/${encodeURIComponent(id)}/evidence-map`;
export const evidenceApi = {
  load: (id: string) => request<EvidenceMap>(path(id)),
  import: (id: string, document: unknown) => request<EvidenceMap>(path(id), json("PUT", document)),
  compare: (id: string, context: EvidenceContext) => request<{ digest: string; candidates: EvidenceCandidate[] }>(`${path(id)}/candidates`, json("POST", context)),
  use: (id: string, context: EvidenceContext, candidateId: string, mapDigest: string, requestId: string) =>
    request<{ moveId: string }>(`${path(id)}/use`, json("POST", { ...context, candidateId, mapDigest, requestId })),
};
