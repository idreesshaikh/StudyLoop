/* The study folder participants' links open. Pure helpers, no browser APIs. */

export type StudyWorkspace =
  | { kind: null }
  | { kind: "path"; path: string; updatedAt: string }
  | {
      kind: "archive";
      filename: string;
      sha256: string;
      size: number;
      updatedAt: string;
    };

/** Mirrors the server's `workspace.validate_path`, so a bad path is caught
 *  before the round trip. The server stays the authority. */
export function workspacePathProblem(raw: string): string | null {
  const value = raw.trim();
  if (!value) return "Enter where the folder is on participants’ computers.";
  if (/^https?:\/\//i.test(value) || /\.(zip|tar|tgz|tar\.gz)$/i.test(value)) {
    return "This is a web address or an archive, not a folder. Choose a zip of the folder instead.";
  }
  const absolute =
    value.startsWith("/") ||
    value.startsWith("~/") ||
    value.startsWith("file://") ||
    /^[A-Za-z]:[\\/]/.test(value);
  if (!absolute) {
    return "Enter the full path, starting with /, ~/ or a drive such as C:\\.";
  }
  if (value.split(/[\\/]/).includes("..")) return "Enter the path without “..”.";
  return null;
}

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

const WORKSPACE_ZIP_LIMIT_BYTES = 50 * 1024 * 1024;

/** A problem with a chosen file before upload, or null. */
export function workspaceFileProblem(file: {
  name: string;
  size: number;
}): string | null {
  if (!/\.zip$/i.test(file.name)) return "Choose a .zip of the study folder.";
  if (file.size > WORKSPACE_ZIP_LIMIT_BYTES) {
    return `The zip is larger than ${formatBytes(WORKSPACE_ZIP_LIMIT_BYTES)}. Choose a smaller one.`;
  }
  return null;
}
