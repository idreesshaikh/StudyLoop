import { Checkbox } from "@/components/ui/checkbox";
import type { EvidenceCandidate, EvidenceSource } from "@/lib/evidenceApi";
import { recipeLabel } from "@/lib/recipeLabels";
import { captureTokenLabel } from "@/lib/uiText";
import { Section } from "./Section";

/** A source the researcher has to judge: someone reviewed it and it may apply. */
const judged = (source: EvidenceSource) =>
  source.review.status === "reviewed" && source.kind !== "reported-method-use" && ["compatible", "conditional"].includes(source.applicability.status);

/** What a method rests on and what it needs. `onConfirm` offers the sources to check. */
export function EvidenceDetails({ candidate, confirmed = [], onConfirm }: {
  candidate: EvidenceCandidate;
  confirmed?: string[];
  onConfirm?: (sourceId: string, fits: boolean) => void;
}) {
  const { study, sources } = candidate;
  const recorder = (measureId: string) => study.captureRequirements.find((need) => need.measureId === measureId)?.producer;
  return (
    <>
      <Section id={`${candidate.id}-sources`} heading="Sources">
        {sources.map((source) => {
          const { title, source: address } = source.publication;
          return (
            <div key={source.id} className="flex flex-col gap-1.5 [overflow-wrap:anywhere]">
              <p className="type-body text-text">{source.claim}</p>
              <blockquote className="type-body text-text-muted">“{source.passage.text}”</blockquote>
              <p className="type-note text-text-muted">
                {/^https?:/i.test(address) ? <a href={address} target="_blank" rel="noopener noreferrer" className="text-accent hover:underline">{title}</a> : title}, {source.passage.location}
              </p>
              {source.review.status !== "reviewed" && <p className="type-note text-text-muted">Nobody has reviewed this yet.</p>}
              {onConfirm && judged(source) && (
                <Checkbox
                  label="This fits my study"
                  description={source.applicability.context}
                  checked={confirmed.includes(source.id)}
                  onChange={(event) => onConfirm(source.id, event.target.checked)}
                />
              )}
            </div>
          );
        })}
      </Section>
      <Section
        id={`${candidate.id}-needs`}
        heading="What it measures"
        items={study.measures.map((measure) => ({
          label: measure.definition ?? captureTokenLabel(measure.id),
          text: captureTokenLabel(recorder(measure.id) ?? measure.instrument ?? "Not stated"),
          detail: measure.analysisRecipe ? recipeLabel(measure.analysisRecipe) : undefined,
        }))}
      />
      <Section
        id={`${candidate.id}-limits`}
        heading="Limits"
        items={[...(study.limitations ?? []), ...(study.analysisAssumptions ?? [])].map((text) => ({ text }))}
      />
    </>
  );
}
