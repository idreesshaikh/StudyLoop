import { StuckRegion } from './types';

/**
 * The stuck region as it is written to the event log.
 *
 * The detector keys regions by the file's full path, which the stuck prompt
 * needs to find the editor. That path contains the participant's user name,
 * and the consent statement promises file paths relative to the workspace, so
 * recorded events carry the workspace-relative path instead, or `external`
 * for a file outside the workspace: the same values the behavior leg records.
 */
export function recordedRegion(
  region: StuckRegion,
  workspaceRelative: (file: string) => string | undefined,
): StuckRegion {
  return { ...region, file: workspaceRelative(region.file) ?? 'external' };
}
