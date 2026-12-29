import * as React from "react";
import { CircleAlert } from "lucide-react";
import { cn } from "@/lib/cn";
import { Label } from "@/components/ui/label";

/* The single field layout: label (control size), 6px to the control, then a
 * line for the hint (muted caption). An error (critical caption with an icon, so
 * colour is never the only signal) takes the hint's place, so nothing below moves. Wires id, aria-describedby and
 * aria-invalid onto its one child control. */
export function Field({
  label,
  id,
  hint,
  error,
  required,
  announceError,
  action,
  className,
  children,
}: {
  label: React.ReactNode;
  id?: string;
  hint?: React.ReactNode;
  error?: React.ReactNode;
  required?: boolean;
  /** For a form with no error summary, such as one with a single field. */
  announceError?: boolean;
  /** Quiet control on the label row, e.g. Remove. */
  action?: React.ReactNode;
  className?: string;
  children: React.ReactElement<Record<string, unknown>>;
}) {
  const auto = React.useId();
  const fieldId = id ?? auto;
  const noteId = error || hint ? `${fieldId}-${error ? "error" : "hint"}` : undefined;
  const describedBy = [children.props["aria-describedby"], noteId].filter(Boolean).join(" ") || undefined;
  return (
    <div className={cn("field", className)}>
      <div className="flex min-h-6 items-baseline justify-between gap-2">
        {/* Required is a state of the control, not part of its name: the
          * accessible name stays the visible label (WCAG 2.5.3), so voice
          * control "click Study name" still matches. */}
        <Label htmlFor={fieldId}>{label}</Label>
        {action}
      </div>
      {React.cloneElement(children, {
        id: fieldId,
        "aria-required": required || undefined,
        "aria-describedby": describedBy,
        "aria-invalid": error ? true : undefined,
        ...(children.props.stepper && typeof label === "string" ? { stepperLabel: label } : {}),
      })}
      {/* No live region here: aria-describedby reads the slot with the field, and a
        * form that fails says so once, in its own summary or `announceError`. */}
      <div className="field-slot">
        {hint && !error && (
          <p id={noteId} className="type-note text-text-muted">
            {hint}
          </p>
        )}
        {error && (
          <p id={noteId} role={announceError ? "alert" : undefined} className="flex items-start gap-1 type-note text-critical">
            <CircleAlert className="mt-0.5 size-4 shrink-0" aria-hidden />
            <span>{error}</span>
          </p>
        )}
      </div>
    </div>
  );
}
