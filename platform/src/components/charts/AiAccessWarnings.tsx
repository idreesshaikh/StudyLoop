import { Link } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { Notice } from "@/components/ui/notice";
import { fieldId } from "@/lib/manualProtocol";
import type { AiAccessWarning } from "@/lib/plannerApi";
import { editProtocol } from "@/lib/studyTabs";

/* Review warnings about how a study confirms AI use or non-use. The wording
 * comes from the protocol package over the API, so it is rendered as given and
 * never rephrased here. An empty list renders nothing. */
export function AiAccessWarnings({ warnings }: { warnings: AiAccessWarning[] }) {
  if (warnings.length === 0) return null;
  return (
    <Notice
      aria-label="AI rules"
      role="group"
      action={
        <Button asChild size="sm" variant="secondary">
          <Link to={editProtocol(fieldId.aiRules)}>Edit AI rules</Link>
        </Button>
      }
    >
      <div className="flex flex-col gap-3">
        {warnings.map((w) => (
          <div key={`${w.code}:${w.condition ?? ""}`} className="flex flex-col gap-0.5">
            <p>{w.message}</p>
            <p className="type-note text-text-muted">{w.suggestions.join(" ")}</p>
          </div>
        ))}
      </div>
    </Notice>
  );
}
