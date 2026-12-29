import * as vscode from 'vscode';

/**
 * The path StudyCode records for a file: relative to the workspace folder that
 * contains it, or undefined for a file outside the workspace. Full paths name
 * the participant's home folder and are never recorded.
 */
export function workspaceRelativePath(uri: vscode.Uri): string | undefined {
  const inWorkspace =
    uri.scheme === 'file' &&
    vscode.workspace.getWorkspaceFolder(uri) !== undefined;
  return inWorkspace ? vscode.workspace.asRelativePath(uri, false) : undefined;
}
