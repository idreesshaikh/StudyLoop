/* What is captured, for the settings that new links get and for the ones a
 * link already has. The catalog names the settings; this decides their value.
 * An unset switch is not an off switch: a paired editor falls back to the
 * extension's own defaults, so those count as part of the answer. */
import type {
  EnrollmentTokenCaptureConfig,
  EnrollmentTokenView,
  ToggleCatalogEntry,
} from "../../lib/api.ts";
import { captureTokenLabel } from "../../lib/uiText.ts";

/** `extension/package.json` defaults for the switches the catalog lists. */
const EDITOR_DEFAULTS: Record<string, boolean> = {
  "stuck.enabled": true,
  "ideHealth.enabled": false,
  "behavior.enabled": true,
  "behavior.captureAiLifecycle": true,
  "behavior.captureVisibleRanges": true,
  "behavior.captureClipboard": true,
};
const DEFAULT_FATIGUE_MINUTES = 15;

/** One value a link was issued with, `null` when its protocol left it unset. */
interface LinkSetting {
  instrument: string;
  path: string[];
  value: unknown;
}

export interface CaptureFact {
  key: string;
  label: string;
  description?: string;
  /** On or off for a switch, words for anything else. */
  value: boolean | string;
  /** The setting behind it, when it can be switched. */
  entry?: ToggleCatalogEntry;
  /** Depends on the switch above it. */
  child?: boolean;
  /** That switch is off, so this records nothing. */
  idle?: boolean;
  /** Set for this one link instead of following the study. */
  own?: boolean;
}

export interface CaptureFacts {
  /** Recorded by the extension in the participant's editor. */
  editor: CaptureFact[];
  /** Recorded only when somebody runs the matching tool. */
  runner: CaptureFact[];
}

export type Changes = Record<string, { instrument: string; path: string[]; value: boolean }>;

const ABSENT = Symbol("not part of this link");
const POLICY: Record<string, string> = {
  "metadata-only": "Sizes and timings only",
  redacted: "Text, with names and strings masked",
  full: "Full text",
};
/** Tools that are run outside the editor and have a switch of their own. */
const SWITCHED_PRODUCERS: Record<string, string> = { metrics: "metrics", agentCapture: "agent-capture" };

export const settingKey = (s: { instrument: string; path: string[] }) => [s.instrument, ...s.path].join(".");

function isSwitch(entry: ToggleCatalogEntry): boolean {
  const leaf = entry.path[entry.path.length - 1];
  return typeof entry.currentValue === "boolean" || leaf === "enabled" || /^(capture|correlate)/.test(leaf);
}

function switchValue(entry: ToggleCatalogEntry, declared: unknown): boolean {
  if (typeof declared === "boolean") return declared;
  if (entry.instrument === "studycode") return EDITOR_DEFAULTS[entry.path.join(".")] ?? false;
  // A runner that is configured at all runs unless it says otherwise.
  return entry.path.length === 1 && entry.path[0] === "enabled";
}

function facts(
  catalog: ToggleCatalogEntry[],
  producers: Record<string, string>,
  declared: (entry: ToggleCatalogEntry) => unknown,
  own: (entry: ToggleCatalogEntry) => boolean,
): CaptureFacts {
  const known = catalog.flatMap((entry) => {
    const value = declared(entry);
    return value === ABSENT ? [] : [{ entry, value }];
  });
  const masters = known
    .filter(({ entry }) => entry.path[entry.path.length - 1] === "enabled")
    .map(({ entry, value }) => ({ entry, prefix: entry.path.slice(0, -1), on: switchValue(entry, value) }));
  const masterOf = (entry: ToggleCatalogEntry) =>
    masters
      .filter(
        (m) =>
          m.entry !== entry &&
          m.entry.instrument === entry.instrument &&
          m.prefix.every((part, i) => entry.path[i] === part),
      )
      .sort((a, b) => b.prefix.length - a.prefix.length)[0];

  const editor: CaptureFact[] = [];
  const runner: CaptureFact[] = [];
  const place = (fact: CaptureFact, entry: ToggleCatalogEntry, master?: ToggleCatalogEntry) => {
    const list = entry.instrument === "studycode" ? editor : runner;
    if (!master) return list.push(fact);
    // Under the switch it depends on, after the settings already there.
    const at = list.findIndex((f) => f.key === settingKey(master));
    let end = at + 1;
    while (list[end]?.child) end += 1;
    return list.splice(at < 0 ? list.length : end, 0, fact);
  };
  const ordered = [...known].sort((a, b) => Number(Boolean(masterOf(a.entry))) - Number(Boolean(masterOf(b.entry))));
  for (const { entry, value } of ordered) {
    const key = settingKey(entry);
    const master = masterOf(entry);
    const under = { child: Boolean(master), idle: Boolean(master && !master.on) };
    if (isSwitch(entry)) {
      place(
        {
          key,
          label: entry.label,
          description: entry.description,
          value: switchValue(entry, value),
          entry,
          ...under,
          own: own(entry),
        },
        entry,
        master?.entry,
      );
    } else if (key === "studycode.fatigue.intervalMinutes") {
      const minutes = typeof value === "number" ? value : DEFAULT_FATIGUE_MINUTES;
      editor.push({ key, label: entry.label, value: `Every ${minutes} min` });
    } else if (key === "agentCapture.contentPolicy") {
      place(
        { key, label: entry.label, value: POLICY[String(value)] ?? POLICY["metadata-only"], ...under },
        entry,
        master?.entry,
      );
    }
  }
  for (const [id, state] of Object.entries(producers)) {
    // Derived measures follow the agent's own data; nobody runs them by hand.
    if (state !== "external-required" || id === "agent-derived") continue;
    const switched = catalog.some((entry) => SWITCHED_PRODUCERS[entry.instrument] === id);
    if (!switched) runner.unshift({ key: id, label: captureTokenLabel(id), value: true });
  }
  return { editor, runner };
}

/** What links created from now on will capture, with `changes` on top. */
export function studyFacts(
  catalog: ToggleCatalogEntry[],
  producers: Record<string, string>,
  changes: Changes = {},
): CaptureFacts {
  return facts(
    catalog,
    producers,
    (entry) => changes[settingKey(entry)]?.value ?? entry.currentValue,
    (entry) => settingKey(entry) in changes,
  );
}

/** What one link captures, or null when the server couldn't say. It keeps the
 * protocol it was created under, so its values come from the link, never from
 * the study as it is now. */
export function linkFacts(catalog: ToggleCatalogEntry[], link: EnrollmentTokenView): CaptureFacts | null {
  const config = link.captureConfig as
    | (EnrollmentTokenCaptureConfig & { settings?: LinkSetting[] })
    | null
    | undefined;
  if (!config?.settings) return null;
  const values = new Map(config.settings.map((s) => [settingKey(s), s.value]));
  const own = new Set(link.captureOverrides?.toggles.map(settingKey));
  return facts(
    catalog,
    config.producerStates ?? {},
    (entry) => {
      const key = settingKey(entry);
      if (values.has(key)) return values.get(key);
      // A tool added to the study after this link was created isn't in it.
      return entry.path[entry.path.length - 1] === "enabled" ? false : ABSENT;
    },
    (entry) => own.has(settingKey(entry)),
  );
}
