/* What a participant needs to join from VS Code: the capture extension, a
 * pairing link that opens it, and a line to paste when the link does nothing. */

/** `publisher.name` from extension/package.json, exactly as VS Code resolves it. */
const EXTENSION_ID = "idreesrazak.studycode";

/** The name VS Code shows in its Extensions list (the manifest's displayName). */
export const EXTENSION_NAME = "StudyCode";

/** The command that accepts a pasted connection line. */
const CONNECT_COMMAND = "StudyCode: Connect to Study";

/* The extension is a `.vsix` on GitHub, not a Marketplace listing, so a
 * `vscode://` link can't install it on demand: the file has to come first. */
export const EXTENSION_RELEASES_URL =
  "https://github.com/idreesshaikh/StudyLoop/releases/latest";

/** The deep link that pairs an installed editor with one participant link. */
export function vscodeDeepLink(connectionString: string): string {
  return `vscode://${EXTENSION_ID}/pair?c=${encodeURIComponent(connectionString)}`;
}

/** A message a participant can follow from start to finish. It never names
 * their condition. */
export function invitationText(connectionString: string, singleUse = false): string {
  return [
    "You’re invited to take part in a study in Visual Studio Code.",
    "",
    `1. Install the ${EXTENSION_NAME} extension. Download the .vsix file from ${EXTENSION_RELEASES_URL}`,
    "   In VS Code, open the Command Palette (Ctrl+Shift+P, or Cmd+Shift+P on a Mac), choose “Extensions: Install from VSIX…” and pick the file.",
    "",
    "2. Open your personal link:",
    `   ${vscodeDeepLink(connectionString)}`,
    "",
    `   If VS Code doesn’t open, open the Command Palette there, choose “${CONNECT_COMMAND}” and paste this line:`,
    `   ${connectionString}`,
    "",
    "VS Code then shows what the study records and asks for your consent. Nothing you do is recorded before you agree.",
    singleUse
      ? "The link is only for you and works once, so please don’t share it."
      : "The link is only for you, so please don’t share it.",
  ].join("\n");
}

/** Whether an address reaches nothing but the computer it is opened on. */
export function onlyOnThisComputer(address: string): boolean {
  try {
    const { hostname } = new URL(address);
    return /^(localhost|.+\.localhost|127(\.\d+){3}|0\.0\.0\.0|\[::1?\])$/.test(hostname);
  } catch {
    return false;
  }
}
