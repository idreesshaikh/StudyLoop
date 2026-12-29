import * as React from "react";
import { Minus, Plus } from "lucide-react";
import { cn } from "@/lib/cn";
import { stepNumber } from "@/lib/fieldStep";
import { formatNumberText, parseNumberText, sameNumber, tidy } from "@/lib/numberText";

/* Text field. Every field in the app wears `.control` (index.css): one
 * height, border, radius, no shadow, one focus ring. A measured value passes
 * `quantity`: digits of one width, starting on the same edge as every other
 * field, with the unit at the far side.
 *
 * `unit` and `stepper` turn the field into an input GROUP: the field, its unit
 * (plain muted text) and a quiet -/+ stepper share ONE border and radius. The
 * native number spinners are always hidden; arrow keys still step. */
interface InputProps extends React.InputHTMLAttributes<HTMLInputElement> {
  quantity?: boolean;
  unit?: string;
  /** Number inputs only: integrated -/+ buttons (arrow keys work regardless). */
  stepper?: boolean;
  stepperLabel?: string;
  /** Replaces the stepper's own stepping (NumberInput steps its own text). */
  onStepRequest?: (direction: 1 | -1) => void;
}

export const Input = React.forwardRef<HTMLInputElement, InputProps>(
  ({ className, quantity, unit, stepper, stepperLabel, onStepRequest, ...props }, ref) => {
    const inner = React.useRef<HTMLInputElement | null>(null);
    const setRef = (node: HTMLInputElement | null) => {
      inner.current = node;
      if (typeof ref === "function") ref(node);
      else if (ref) ref.current = node;
    };
    const grouped = Boolean(unit || stepper);

    const step = (direction: 1 | -1) => {
      if (onStepRequest) return onStepRequest(direction);
      const el = inner.current;
      if (!el) return;
      const num = (v: string | number | undefined) => (v === undefined || v === "" ? undefined : Number(v));
      const next = stepNumber(el.value, direction, {
        min: num(props.min),
        max: num(props.max),
        step: num(props.step) ?? 1,
      });
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
      setter?.call(el, next);
      el.dispatchEvent(new Event("input", { bubbles: true }));
    };

    const field = (
      <input
        ref={setRef}
        className={cn(
          grouped ? "control-bare focus-ring-owned" : "control min-w-0",
          quantity ? "type-body tabular" : "type-body",
          className,
        )}
        {...props}
      />
    );
    if (!grouped) return field;

    const label = stepperLabel ?? props["aria-label"] ?? "value";
    return (
      <div className="control control-group">
        {field}
        {unit && <span className="control-suffix type-caption">{unit}</span>}
        {stepper && (
          /* Out of the tab order, like native spinners: arrow keys do the same. */
          <>
            <button type="button" tabIndex={-1} className="control-step" aria-label={`Decrease ${label}`} disabled={props.disabled || props.readOnly} onClick={() => step(-1)}>
              <Minus className="size-4" aria-hidden />
            </button>
            <button type="button" tabIndex={-1} className="control-step" aria-label={`Increase ${label}`} disabled={props.disabled || props.readOnly} onClick={() => step(1)}>
              <Plus className="size-4" aria-hidden />
            </button>
          </>
        )}
      </div>
    );
  },
);
Input.displayName = "Input";

/* A number someone types. It keeps their text exactly as typed (so "0.0",
 * "-0" and "0,05" survive every keystroke) and reports the number it means,
 * or null while it means none yet. A dot or a comma works as the decimal
 * separator. `scale` shows a stored fraction as a percentage: value 0.05 with
 * scale 100 shows "5" and typing "7" reports 0.07. Arrow keys step, as on a
 * native number field, and the field is announced as a spin button. */
interface NumberInputProps
  extends Omit<InputProps, "type" | "value" | "defaultValue" | "onChange" | "min" | "max" | "step" | "onStepRequest"> {
  value: number | null;
  onValueChange: (value: number | null) => void;
  /** Bounds and step in the units shown in the field. */
  min?: number;
  max?: number;
  step?: number;
  integer?: boolean;
  scale?: number;
}

export const NumberInput = React.forwardRef<HTMLInputElement, NumberInputProps>(
  ({ value, onValueChange, min, max, step = 1, integer, scale = 1, onKeyDown, onBlur, ...props }, ref) => {
    const [text, setText] = React.useState(() => formatNumberText(value === null ? null : value * scale));
    const typed = parseNumberText(text, { integer });
    const meant = typed === null ? null : tidy(typed / scale);
    /* The form changed the number itself (a reload, a reset): show it. While
     * the text already means this number, keep the text as typed. */
    const shown = formatNumberText(value === null ? null : value * scale);
    if (!sameNumber(meant, value) && text !== shown) setText(shown);

    const report = (next: string) => {
      setText(next);
      const parsed = parseNumberText(next, { integer });
      onValueChange(parsed === null ? null : tidy(parsed / scale));
    };
    const stepBy = (direction: 1 | -1) => {
      if (props.readOnly || props.disabled) return;
      const next = stepNumber(typed === null ? "" : String(typed), direction, { min, max, step });
      report(formatNumberText(Number(next)));
    };
    const negative = min === undefined || min < 0;
    return (
      <Input
        ref={ref}
        type="text"
        role="spinbutton"
        inputMode={negative ? "text" : integer ? "numeric" : "decimal"}
        autoComplete="off"
        spellCheck={false}
        aria-valuenow={typed ?? undefined}
        aria-valuemin={min}
        aria-valuemax={max}
        aria-valuetext={text ? (props.unit ? `${text} ${props.unit}` : text) : undefined}
        value={text}
        onChange={(event) => report(event.target.value)}
        onKeyDown={(event) => {
          onKeyDown?.(event);
          if (event.defaultPrevented || event.altKey || event.metaKey || event.ctrlKey) return;
          if (event.key === "ArrowUp" || event.key === "ArrowDown") {
            event.preventDefault();
            stepBy(event.key === "ArrowUp" ? 1 : -1);
          }
        }}
        onBlur={(event) => {
          /* Settle what was typed into how the number is written ("5." -> "5"). */
          if (typed !== null) setText(formatNumberText(typed));
          onBlur?.(event);
        }}
        onStepRequest={stepBy}
        {...props}
      />
    );
  },
);
NumberInput.displayName = "NumberInput";
