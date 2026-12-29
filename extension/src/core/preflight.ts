/**
 * The "will capture / will not capture" summary shown before a session's clock
 * arms (FR-INST-21). A forgotten toggle is caught here, before any task data is
 * recorded  -  the hard-wall alternative to mid-session reconfiguration (wall #6).
 */

export interface PreflightItem {
  /** The `studycode.`-stripped flag key. */
  key: string;
  /** Plain-language name for the participant/researcher. */
  label: string;
  on: boolean;
}

/** The capture toggles worth surfacing, in display order. Extend as instruments
 * are added; unknown flags in the config are ignored, missing ones read off. */
const TRACKED: { key: string; label: string }[] = [
  { key: 'stuck.enabled', label: 'Questions when stuck' },
  { key: 'behavior.captureEditBursts', label: 'Edits' },
  { key: 'behavior.captureAiLifecycle', label: 'Inline suggestions' },
  { key: 'behavior.captureClipboard', label: 'Pastes' },
  { key: 'behavior.captureVisibleRanges', label: 'Lines on screen' },
  { key: 'behavior.captureFocus', label: 'Window and file switches' },
  { key: 'behavior.captureHeartbeat', label: 'Active and idle time' },
  { key: 'behavior.captureAttention', label: 'Time on code' },
];

export function preflightSummary(
  flags: Record<string, unknown>,
  producers?: unknown,
): PreflightItem[] {
  const items = TRACKED.map(({ key, label }) => ({
    key,
    label,
    on: flags[key] === true,
  }));
  if (!producers || typeof producers !== 'object' || Array.isArray(producers)) {
    return items;
  }
  for (const [id, raw] of Object.entries(
    producers as Record<string, unknown>,
  )) {
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) continue;
    const producer = raw as Record<string, unknown>;
    const state =
      typeof producer.state === 'string' ? producer.state : 'unavailable';
    const reason = typeof producer.reason === 'string' ? producer.reason : '';
    items.push({
      key: `producer.${id}`,
      label: `Producer: ${id}`,
      on: state === 'enabled',
    });
    if (state !== 'enabled') {
      items.push({
        key: `producer.${id}.detail`,
        label: `${id}: ${state}${reason ? ` (${reason})` : ''}`,
        on: false,
      });
    }
  }
  return items;
}
