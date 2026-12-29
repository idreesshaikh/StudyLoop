import { request as req } from "./http";

/** A study design to start from (templates/designs.yaml), with the protocol it makes. */
export interface Design {
  id: string;
  section: string;
  title: string;
  /** What it shows, in one line. */
  line: string;
  /** When it fits. */
  use: string;
  /** Its main risk. */
  watch: string;
  papers: { name: string; url: string }[];
  protocol: Record<string, unknown>;
}

export const templatesApi = {
  list: () => req<Design[]>("/templates"),
};
