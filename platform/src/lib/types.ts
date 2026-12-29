/* The design conversation, as the page shows it. */

/** What a reply changed in the plan. */
export interface PlanChange {
  moveId: string;
  /** The parts that changed, in words. */
  text: string;
  undone: boolean;
}

/** One question of the assistant's, with answers the researcher can send as they are.
 * Without `ask` they are replies to the text above. */
export interface TurnQuestion {
  ask: string;
  options: string[];
}

/** A published study like this one, from the literature library. */
export interface SimilarStudy {
  ref: string;
  title: string;
  authors?: string[];
  year?: number;
  venue?: string;
  /** `doi:…` or `arXiv:…`. */
  identifier?: string;
  abstract?: string;
  /** Who took part, in the abstract's own words. */
  people?: string;
  design?: "within" | "between" | "";
  inStudy?: boolean;
  /** How the reply names it, when it does. */
  cited?: string;
}

export interface Turn {
  turnId: string;
  role: "researcher" | "platform";
  text: string;
  source?: "llm" | "scripted";
  questions: TurnQuestion[];
  similar: SimilarStudy[];
  change?: PlanChange;
}
