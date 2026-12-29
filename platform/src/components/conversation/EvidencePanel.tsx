import { useRef, useState } from "react";
import { EmptyState } from "@/components/shell/EmptyState";
import { Button } from "@/components/ui/button";
import { Dialog, DialogBody, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Field } from "@/components/ui/field";
import { Select } from "@/components/ui/select";
import { announce } from "@/lib/announce";
import { cn } from "@/lib/cn";
import { evidenceApi, type EvidenceCandidate, type EvidenceContext } from "@/lib/evidenceApi";
import { CHOSEN_ROW } from "@/lib/layout";
import { designLabel } from "@/lib/protocolFormat";
import { captureTokenLabel, plainErrorMessage } from "@/lib/uiText";
import { useAsync } from "@/lib/useAsync";
import { EvidenceDetails } from "./EvidenceDetails";
import { Section } from "./Section";

const STATUS = {
  compatible: "Fits your study",
  conditional: "Fits with conditions",
  "insufficient-evidence": "Not enough known",
  incompatible: "Doesn’t fit",
};
const statusOf = ({ status, unanswered, missingFacts }: EvidenceCandidate) =>
  status === "insufficient-evidence" && unanswered.length && !missingFacts.length ? "Not checked yet" : STATUS[status];
const unique = (values: (string | null | undefined)[]) => [...new Set(values.filter((value): value is string => Boolean(value)))];

/* Compare methods: published designs from an imported evidence map, checked against this study.
 * The methods stand on the left, the chosen one on the right. */
export function EvidenceDialog({ open, onOpenChange, studyId, questions, onUsed }: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  studyId: string;
  /** The draft's research questions. */
  questions: string[];
  onUsed: () => Promise<void>;
}) {
  // The methods arrive after the dialog, so it opens on its title.
  const title = useRef<HTMLHeadingElement>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const [study, setStudy] = useState({ query: "", population: "", task: "", construct: "" });
  const [confirmed, setConfirmed] = useState<string[]>([]);
  const [chosen, setChosen] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState<"import" | "use" | null>(null);
  const request = useRef<{ key: string; id: string } | null>(null);

  const map = useAsync(() => (open ? evidenceApi.load(studyId) : Promise.resolve(null)), [studyId, open]);
  const studies = map.data?.document?.studies ?? [];
  const choices = [
    { key: "query", label: "Research question", values: questions },
    { key: "population", label: "Participants", values: unique(studies.map((s) => s.population)) },
    { key: "task", label: "Task", values: unique(studies.flatMap((s) => s.tasks ?? [])) },
    { key: "construct", label: "Measure", values: unique(studies.flatMap((s) => s.constructs)) },
  ] as const;
  const context: EvidenceContext = {
    ...study,
    query: study.query || (questions.length === 1 ? questions[0] : ""),
    confirmedRelationIds: confirmed,
    // Every method says what it needs, so none is hidden for a tool not ticked here.
    producers: unique(studies.flatMap((s) => s.captureRequirements.map((need) => need.producer))),
    instruments: unique(studies.flatMap((s) => s.measures.map((measure) => measure.instrument))),
  };
  const key = JSON.stringify([map.data?.digest, context]);
  const compared = useAsync(
    async () => (map.data?.document ? { key, ...(await evidenceApi.compare(studyId, context)) } : null),
    [studyId, key],
  );
  // In the map's order, so a method keeps its place while the study is being described.
  const methods = studies.flatMap(({ id }) => compared.data?.candidates.filter((candidate) => candidate.id === id) ?? []);
  const method = methods.find((candidate) => candidate.id === chosen) ?? methods[0];
  const unanswered = [...(questions.length > 1 && !study.query ? ["Choose your research question."] : []), ...(method?.unanswered ?? [])];
  const usable = method && compared.data?.key === key && !unanswered.length && (method.status === "compatible" || method.status === "conditional");
  const problem = error || map.error || compared.error;

  async function importFile(file?: File) {
    if (!file) return;
    setBusy("import");
    setError("");
    try {
      if (file.size > 1_000_000) throw new Error("Choose a JSON evidence map smaller than 1 MB.");
      const document: unknown = await file.text().then(JSON.parse).catch(() => {
        throw new Error("This file isn’t an evidence map. Choose the .json file it was saved as.");
      });
      await evidenceApi.import(studyId, document);
      setConfirmed([]);
      map.reload();
      announce("Evidence map imported.");
    } catch (e) {
      setError(plainErrorMessage(e, "The map couldn’t be imported. Try again."));
    } finally {
      setBusy(null);
    }
  }

  async function use() {
    if (!usable || busy || !compared.data) return;
    setBusy("use");
    setError("");
    // The same choice keeps its request id, so sending it twice makes one change.
    const choice = `${method.id} ${key}`;
    if (request.current?.key !== choice) request.current = { key: choice, id: crypto.randomUUID() };
    try {
      await evidenceApi.use(studyId, context, method.id, compared.data.digest, request.current.id);
      await onUsed();
    } catch (e) {
      setError(plainErrorMessage(e, "The choice couldn’t be saved. Try again."));
    } finally {
      setBusy(null);
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="dialog--form" initialFocus={title}>
        <DialogHeader>
          <DialogTitle ref={title} tabIndex={-1} className="outline-none">Compare methods</DialogTitle>
          <DialogDescription>{map.data?.document?.description ?? "Published designs from an evidence map, checked against your study."}</DialogDescription>
        </DialogHeader>
        <DialogBody className={method && "form-body"}>
          {method ? (
            <>
              <nav aria-label="Methods" className="form-index form-index--choice">
                {methods.map((candidate) => (
                  <button
                    key={candidate.id}
                    type="button"
                    aria-current={candidate === method || undefined}
                    className={cn("w-full rounded-control px-3 py-2 text-left hover:bg-fill", CHOSEN_ROW)}
                    onClick={() => setChosen(candidate.id)}
                  >
                    <span className="block type-body text-text">{designLabel(candidate.designFamily ?? "Design not stated")}</span>
                    <span className="block type-note text-text-muted">{statusOf(candidate)}</span>
                  </button>
                ))}
              </nav>
              <div className="flex min-w-0 flex-col gap-section">
                <Section id="methods-study" heading="Your study">
                  <div className="grid gap-4 sm:grid-cols-3">
                    {choices.filter(({ key: field, values }) => values.length > (field === "query" ? 1 : 0)).map(({ key: field, label, values }) => (
                      <Field key={field} label={label} className={field === "query" ? "sm:col-span-3" : undefined}>
                        <Select
                          value={study[field] || undefined}
                          placeholder="Choose…"
                          options={values.map((value) => ({ value, label: field === "construct" ? captureTokenLabel(value) : value }))}
                          onValueChange={(value) => {
                            setStudy((current) => ({ ...current, [field]: value }));
                            setConfirmed([]);
                          }}
                        />
                      </Field>
                    ))}
                  </div>
                </Section>
                <Section
                  id="methods-chosen"
                  heading={statusOf(method)}
                  items={unique([...method.missingFacts, ...method.reasons, ...method.constraints]).map((text) => ({ text }))}
                />
                <EvidenceDetails
                  candidate={method}
                  confirmed={confirmed}
                  onConfirm={(id, fits) => setConfirmed((current) => (fits ? [...current, id] : current.filter((other) => other !== id)))}
                />
              </div>
            </>
          ) : (
            !map.loading && !compared.loading && !map.error && (
              <EmptyState headingLevel={3} title="No evidence map yet" line="A map lists published designs with the passages that support them. Import one saved as a JSON file." />
            )
          )}
        </DialogBody>
        <DialogFooter error={problem}>
          <Button variant={method ? "secondary" : "default"} busy={busy === "import"} onClick={() => fileInput.current?.click()}>Import map…</Button>
          <input ref={fileInput} hidden type="file" accept=".json,application/json" onChange={(e) => { void importFile(e.target.files?.[0]); e.target.value = ""; }} />
          {method && (
            <Button busy={busy === "use"} title={unanswered[0]} aria-disabled={usable ? undefined : true} onClick={() => void use()}>Use this design</Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
