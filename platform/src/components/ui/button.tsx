import * as React from "react";
import { Slot } from "@radix-ui/react-slot";
import { cva, type VariantProps } from "class-variance-authority";
import { announceWait } from "@/lib/announce";
import { cn } from "@/lib/cn";

/* Shared buttons. One filled blue action per view (`default`); the choices
 * beside it are `secondary` (grey fill), `plain` (blue text) or `ghost`
 * (neutral text, for icons and toolbars). Colour and disabled states live in
 * index.css under "Button emphasis". */
const buttonVariants = cva(
  "type-control inline-flex shrink-0 items-center justify-center gap-1.5 rounded-control text-center transition-[background-color,color] duration-fast disabled:cursor-not-allowed [&_svg]:size-4 [&_svg]:shrink-0",
  {
    variants: {
      variant: {
        default: "control-primary",
        secondary: "control-secondary",
        plain: "control-quiet",
        ghost:
          "text-text-muted hover:bg-fill hover:text-text active:bg-fill-hover aria-expanded:bg-fill aria-expanded:text-text disabled:bg-transparent disabled:text-text-muted",
        /* A destructive commit: tinted at rest, filled only under the pointer,
         * because a solid red button would read as the suggested next step. */
        danger: "control-danger",
      },
      size: {
        /* 36px, the same as a field, so a button lines up beside one. Coarse
         * pointers get 44px from the global target rule in index.css. */
        default: "min-h-[var(--control-height)] px-4",
        /* Dense rows: table actions, card footers, the compose bar. */
        sm: "min-h-9 px-3",
        icon: "size-[var(--control-height)] px-0",
      },
    },
    defaultVariants: { variant: "default", size: "default" },
  },
);

interface ButtonProps
  extends React.ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof buttonVariants> {
  /** Render as the child element (e.g. a router <Link>) instead of a
   * <button>, keeping the button styling. */
  asChild?: boolean;
  /** This button's own action is running. It ignores presses but keeps the
   * keyboard focus, which the native `disabled` attribute would drop to the
   * page. Its words stay as they are; a turning ring shows that it works. Use
   * `disabled` only for an action that isn't available yet. */
  busy?: boolean;
}

export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant, size, asChild, busy, onClick, ...props }, ref) => {
    const Comp = asChild ? Slot : "button";
    /* The ring is only visible, so a longer wait is also said. */
    React.useEffect(() => (busy ? announceWait() : undefined), [busy]);
    const inactive = busy || props["aria-disabled"] === true || props["aria-disabled"] === "true";
    return (
      <Comp
        ref={ref}
        className={cn(buttonVariants({ variant, size }), className)}
        {...props}
        aria-busy={busy || props["aria-busy"] || undefined}
        /* `disabled` alone is announced inconsistently on a styled button, so
         * the state is always mirrored where assistive technology looks. */
        aria-disabled={props.disabled || inactive || undefined}
        /* Also stops a form submit: Enter in a field presses this button. */
        onClick={inactive ? (event) => event.preventDefault() : onClick}
      />
    );
  },
);
Button.displayName = "Button";
