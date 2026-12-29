import { useRef, useState, type Ref } from "react";
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { api, type ToggleCatalogEntry } from "@/lib/api";
import { announce } from "@/lib/announce";
import { plainErrorMessage } from "@/lib/uiText";
import {
  settingKey,
  studyFacts,
  type CaptureFact,
  type CaptureFacts,
  type Changes,
} from "./captureSummary";

const onOff = (fact: CaptureFact) =>
  fact.idle ? "Off" : typeof fact.value === "string" ? fact.value : fact.value ? "On" : "Off";

const grouped = (facts: CaptureFacts, shown: (fact: CaptureFact) => boolean = () => true) =>
  ([["In VS Code", facts.editor], ["Started separately", facts.runner]] as const)
    .map(([title, items]) => [title, items.filter(shown)] as const)
    .filter(([, items]) => items.length > 0);

/** Every setting with its value, read only. */
export function CaptureFactsList({ facts }: { facts: CaptureFacts }) {
  return (
    <div className="flex flex-col gap-5">
      {grouped(facts).map(([title, items]) => (
          <section key={title} className="flex flex-col gap-1.5">
            <h3 className="type-label text-text">{title}</h3>
            <dl className="flex flex-col divide-y divide-border">
              {items.map((fact) => (
                <div key={fact.key} className="flex items-baseline justify-between gap-4 py-2">
                  <dt className={fact.child ? "pl-4 type-body text-text" : "type-body text-text"}>
                    {fact.label}
                    {fact.own && <span className="ml-2 type-caption text-text-muted">This link only</span>}
                  </dt>
                  <dd className="shrink-0 type-body text-text-muted">{onOff(fact)}</dd>
                </div>
              ))}
            </dl>
          </section>
        ))}
    </div>
  );
}

/** The switches, as checkboxes. One that depends on another stays in its place while that is off. */
function CaptureSwitches({
  facts,
  onChange,
  disabled,
  firstRef,
}: {
  facts: CaptureFacts;
  onChange: (entry: ToggleCatalogEntry, on: boolean) => void;
  disabled?: boolean;
  /** The first switch, for a dialog's initial focus. */
  firstRef?: Ref<HTMLInputElement>;
}) {
  return (
    <div className="flex flex-col gap-5">
      {grouped(facts, (fact) => Boolean(fact.entry)).map(([title, items], group) => (
        <fieldset key={title} className="form-section gap-2">
          <legend className="mb-2 type-label text-text">{title}</legend>
          {items.map((fact, i) => (
            <Checkbox
              key={fact.key}
              ref={group + i === 0 ? firstRef : undefined}
              label={fact.label}
              description={fact.description}
              checked={fact.value === true}
              disabled={disabled || fact.idle}
              rowClassName={fact.child ? "pl-[calc(var(--checkbox-size)+0.625rem)]" : undefined}
              onChange={(event) => onChange(fact.entry!, event.target.checked)}
            />
          ))}
        </fieldset>
      ))}
    </div>
  );
}

/** Adds or drops one switch from a set of changes. */
function withChange(changes: Changes, entry: ToggleCatalogEntry, on: boolean, base: boolean): Changes {
  const key = settingKey(entry);
  const next = { ...changes };
  if (on === base) delete next[key];
  else next[key] = { instrument: entry.instrument, path: entry.path, value: on };
  return next;
}

/** What one change did, in words: "Pastes off". */
const changeText = (catalog: ToggleCatalogEntry[], changes: Changes) =>
  Object.entries(changes)
    .map(([key, change]) => {
      const entry = catalog.find((e) => settingKey(e) === key);
      return `${entry?.label ?? key} ${change.value ? "on" : "off"}`;
    })
    .join(", ");

/* The study's capture for links created from now on. Existing links keep what
 * they were created with, so this never claims to change a participant. Each
 * change is a protocol amendment the server records with its reason. */
export function CaptureForNewLinks({
  studyId,
  catalog,
  producers,
  open,
  onClose,
  onChanged,
}: {
  studyId: string;
  catalog: ToggleCatalogEntry[];
  producers: Record<string, string>;
  open: boolean;
  onClose: () => void;
  onChanged: () => Promise<unknown>;
}) {
  const [draft, setDraft] = useState<Changes>({});
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const firstSwitch = useRef<HTMLInputElement>(null);
  const facts = studyFacts(catalog, producers);
  const current = (entry: ToggleCatalogEntry) =>
    [...facts.editor, ...facts.runner].find((f) => f.key === settingKey(entry))?.value === true;
  const close = () => {
    if (saving) return;
    setDraft({});
    setError("");
    onClose();
  };
  const save = async () => {
    if (saving || !Object.keys(draft).length) return;
    setSaving(true);
    setError("");
    try {
      for (const change of Object.values(draft))
        await api.applyToggle(studyId, { ...change, rationale: "Changed capture for new links on the Run page" });
      await onChanged();
      announce(`Capture for new links updated: ${changeText(catalog, draft)}`);
      setDraft({});
      onClose();
    } catch (e) {
      setError(plainErrorMessage(e, "Capture couldn’t be changed. Check your connection and try again."));
      await onChanged().catch(() => {});
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={(next) => !next && close()}>
      <DialogContent initialFocus={firstSwitch}>
        <DialogHeader>
          <DialogTitle>Capture for new links</DialogTitle>
          <DialogDescription>Links that exist keep what they were created with.</DialogDescription>
        </DialogHeader>
        <DialogBody>
          <CaptureSwitches
            facts={studyFacts(catalog, producers, draft)}
            disabled={saving}
            firstRef={firstSwitch}
            onChange={(entry, on) => setDraft((d) => withChange(d, entry, on, current(entry)))}
          />
        </DialogBody>
        <DialogFooter error={error}>
          <Button variant="secondary" aria-disabled={saving || undefined} onClick={close}>Cancel</Button>
          <Button busy={saving} aria-disabled={!Object.keys(draft).length || undefined} onClick={() => void save()}>Save</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
