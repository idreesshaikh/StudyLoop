/* Words, order and exports for participant links. Pure, no React. */
import type { EnrollmentTokenView } from "../../lib/api.ts";
import { vscodeDeepLink } from "../../lib/extension.ts";
import { conditionLabel } from "../../lib/uiText.ts";

type Status = EnrollmentTokenView["status"];

/** The link states, in the words the whole app uses. */
const STATUS_LABEL: Record<Status, string> = {
  unredeemed: "Not used yet",
  paired: "Connected",
  streaming: "Sending data",
  revoked: "Revoked",
  expired: "Expired",
};

const GRAIN_LABEL: Record<EnrollmentTokenView["grain"], string> = {
  participant: "Per participant",
  session: "Per session",
};

export const statusLabel = (status: string) => STATUS_LABEL[status as Status] ?? "Unknown";

/** Every condition in the order this participant meets them. */
export const conditionOrder = (link: EnrollmentTokenView): string[] =>
  link.conditionOrder?.length ? link.conditionOrder : [link.condition];

export const conditionText = (link: EnrollmentTokenView) =>
  conditionOrder(link).map(conditionLabel).join(", then ");

const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });

/** P2 before P10, P100 after P99. */
export const byParticipant = (a: EnrollmentTokenView, b: EnrollmentTokenView) =>
  collator.compare(a.participantId, b.participantId) || collator.compare(a.id, b.id);

/** Whether a link can still be sent to someone. */
export const shareable = (link: EnrollmentTokenView) => link.status === "unredeemed" && Boolean(link.connectionString);

/* A cell that starts like a formula runs as one in a spreadsheet. */
function cell(value: string): string {
  const safe = /^[=+@\t\r]|^-(?!\d)/.test(value) ? `'${value}` : value;
  return /[",\n\r]/.test(safe) ? `"${safe.replace(/"/g, '""')}"` : safe;
}

const COLUMNS = ["Participant", "Conditions", "Link type", "VS Code link", "Link to paste"];
const fields = (link: EnrollmentTokenView) => [
  link.participantId,
  conditionOrder(link).join(", then "),
  GRAIN_LABEL[link.grain] ?? link.grain,
  vscodeDeepLink(link.connectionString ?? ""),
  link.connectionString ?? "",
];

/** Unused links as a spreadsheet, for a mail merge. */
export function linksCsv(links: EnrollmentTokenView[]): string {
  return [COLUMNS, ...links.map(fields)].map((row) => row.map(cell).join(",")).join("\r\n") + "\r\n";
}

/** The same table, tab separated, so it pastes into a spreadsheet as cells. */
export function linksTable(links: EnrollmentTokenView[]): string {
  return [COLUMNS, ...links.map(fields)].map((row) => row.map((v) => v.replace(/\s+/g, " ")).join("\t")).join("\n");
}
