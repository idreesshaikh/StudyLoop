import * as React from "react";
import {
  Dialog as DialogRoot,
  DialogBackdrop,
  DialogClose,
  DialogContent as DialogContentBase,
  DialogDescription as DialogDescriptionBase,
  DialogTitle as DialogTitleBase,
  DialogTrigger as DialogTriggerBase,
} from "@ui-sdk/react/dialog";
import { X } from "lucide-react";
import { cn } from "@/lib/cn";
import { scrollEdges } from "@/lib/scrollEdges";
import { asChildRender } from "@/components/ui/as-child";
import { ActionError } from "@/components/ui/notice";

/* ui-sdk supplies the top layer, focus trap, Escape, outside press and inert
 * page; content scrolls within the viewport. */
/* The last element focused OUTSIDE any popup. Tracked once, for the whole
 * app, because a dialog opened from state has no trigger to restore focus to,
 * and Safari on macOS does not focus a clicked button, so "the element focused
 * before it opened" is often <body>. A keyboard user who closes a dialog should
 * not restart from tab stop one. */
let lastFocusOutsideDialog: HTMLElement | null = null;
const POPUP = '[role="dialog"], [role="menu"], [role="listbox"]';
if (typeof document !== "undefined") {
  document.addEventListener(
    "pointerdown",
    (event) => {
      if (!(event.target instanceof Element)) return;
      const opener = event.target.closest<HTMLElement>(
        "button, a[href], input, textarea, select, [tabindex]",
      );
      if (opener && !opener.closest(POPUP)) lastFocusOutsideDialog = opener;
    },
    true,
  );
  document.addEventListener(
    "focusin",
    (e) => {
      const t = e.target;
      if (!(t instanceof HTMLElement) || t === document.body || t.closest(POPUP)) return;
      lastFocusOutsideDialog = t;
    },
    true,
  );
}
const returnFocus = () =>
  lastFocusOutsideDialog?.isConnected ? lastFocusOutsideDialog : null;

/* While a dialog closes it still shows what it showed when it was open. A
 * dialog about "this link" is closed by clearing the link, which would empty
 * its title and text as it fades. */
const DialogOpen = React.createContext<boolean | undefined>(undefined);
const Settled = React.memo(
  ({ children }: { open: boolean | undefined; children?: React.ReactNode }) => <>{children}</>,
  (_, next) => next.open === false,
);

export function Dialog({
  open,
  defaultOpen,
  onOpenChange,
  children,
}: {
  open?: boolean;
  defaultOpen?: boolean;
  onOpenChange?: (open: boolean) => void;
  children?: React.ReactNode;
}) {
  /* Rendered at <body>, not in place: in place, every ancestor of the dialog
   * stays outside the inert page (a scroll area that holds it reads as an
   * unreachable region), clicks bubble through wrapping labels, and a dialog's
   * form would nest inside a page form. */
  return (
    <DialogRoot
      container={typeof document === "undefined" ? undefined : document.body}
      open={open}
      defaultOpen={defaultOpen}
      onOpenChange={onOpenChange ? (next) => onOpenChange(next) : undefined}
    >
      <DialogOpen value={open}>{children}</DialogOpen>
    </DialogRoot>
  );
}

/* One dialog that opens as another closes takes its place at once. Fading one out and the next in
 * would show the page between them, as a flash. */
let closedAt = -Infinity;
function useTakeOver(open: boolean | undefined) {
  React.useLayoutEffect(() => {
    if (!open) return;
    const { dataset } = document.documentElement;
    let done = 0;
    if (performance.now() - closedAt < 100) {
      dataset.dialogTakeover = "";
      done = window.setTimeout(() => delete dataset.dialogTakeover, 300);
    }
    return () => {
      closedAt = performance.now();
      if (done) window.clearTimeout(done);
      delete dataset.dialogTakeover;
    };
  }, [open]);
}

type TriggerProps = Omit<React.ComponentProps<"button">, "children" | "value"> & {
  asChild?: boolean;
  children?: React.ReactNode;
};

export function DialogTrigger({ asChild, children, ...props }: TriggerProps) {
  return <DialogTriggerBase {...props} {...asChildRender(asChild, children)} />;
}

const CloseIcon = ({ className }: { className?: string }) => (
  <DialogClose
    aria-label="Close"
    className={cn("dialog-close", className)}
  >
    <X className="size-4.5" aria-hidden />
  </DialogClose>
);

/* Structured dialog: DialogHeader (title, one-line description, close), ONE
 * scrolling DialogBody, and a sticky DialogFooter (secondary left of primary).
 * The whole is capped to the viewport (dvh) so the footer is always visible,
 * and becomes a bottom sheet on phones (`.dialog` in index.css). A dialog
 * with no DialogBody keeps the single scrolling plate (palette, confirmations). */
export function DialogContent({
  className,
  children,
  scrollable = true,
  wide,
  initialFocus,
  fallbackFocus,
  ...props
}: Omit<React.ComponentProps<"div">, "children"> & {
  children?: React.ReactNode;
  scrollable?: boolean;
  /** Structured dialogs only: the wide (44rem) plate. */
  wide?: boolean;
  /** Where focus lands on open. A form names its first field; without one,
   * focus goes to the first control in the dialog. */
  initialFocus?: React.RefObject<HTMLElement | null>;
  /** Where focus goes on close when what opened the dialog no longer exists,
   * such as the row it just deleted. */
  fallbackFocus?: () => HTMLElement | null;
}) {
  const open = React.useContext(DialogOpen);
  useTakeOver(open);
  const structured = React.Children.toArray(children).some(
    (child) => React.isValidElement(child) && child.type === DialogBody,
  );
  return (
    <>
      <DialogBackdrop className="dialog-scrim" />
      <DialogContentBase
        initialFocus={initialFocus && (() => initialFocus.current)}
        finalFocus={() => returnFocus() ?? fallbackFocus?.() ?? null}
        className={cn(
          structured
            ? cn("dialog", wide && "dialog--wide")
            : "dialog-plate",
          className,
        )}
        {...props}
      >
        {structured ? (
          <Settled open={open}>{children}</Settled>
        ) : (
          <>
            {/* When it scrolls, `-mr-1 pr-1` keeps the scrollbar off the text
             * without shifting the content; a body that does not scroll must not
             * carry it (it would widen the dialog past its container). */}
            <div
              className={cn(
                "min-h-0 flex-1",
                scrollable ? "-mr-1 overflow-y-auto pr-1" : "flex flex-col overflow-hidden",
              )}
            >
              <Settled open={open}>{children}</Settled>
            </div>
            <CloseIcon className="absolute right-4 top-4" />
          </>
        )}
      </DialogContentBase>
    </>
  );
}

export const DialogHeader = ({ className, children, ...props }: React.HTMLAttributes<HTMLDivElement>) => (
  <div className={cn("dialog-header", className)} {...props}>
    <div className="flex min-w-0 flex-col gap-1">{children}</div>
    <CloseIcon className="-mr-2" />
  </div>
);

export const DialogBody = ({ className, children, ...props }: React.HTMLAttributes<HTMLDivElement>) => {
  const ref = React.useRef<HTMLDivElement>(null);
  const [edges, setEdges] = React.useState({ above: false, below: false });
  const measure = React.useCallback(() => {
    const el = ref.current;
    if (!el) return;
    const next = scrollEdges(el.scrollTop, el.clientHeight, el.scrollHeight);
    setEdges((cur) => (cur.above === next.above && cur.below === next.below ? cur : next));
  }, []);
  React.useEffect(() => {
    measure();
    const el = ref.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    Array.from(el.children).forEach((child) => observer.observe(child));
    return () => observer.disconnect();
  }, [measure]);
  return (
    <div
      ref={ref}
      onScroll={measure}
      data-more-above={edges.above ? "" : undefined}
      data-more-below={edges.below ? "" : undefined}
      /* A stop in the tab order only while there is something to scroll to. */
      {...(edges.above || edges.below
        ? { tabIndex: 0, role: "region", "aria-label": "Dialog content" }
        : undefined)}
      className={cn("dialog-body", className)}
      {...props}
    >
      {children}
    </div>
  );
};

/** `error` says why the button beside it failed; the dialog keeps its size. */
export const DialogFooter = ({ error, children }: { error?: React.ReactNode; children: React.ReactNode }) => (
  <div className="dialog-footer">
    <ActionError>{error}</ActionError>
    {children}
  </div>
);

export function DialogTitle({ className, ...props }: Omit<React.ComponentProps<"h2">, "children"> & { children?: React.ReactNode }) {
  return <DialogTitleBase className={cn("type-subhead text-text", className)} {...props} />;
}

export function DialogDescription({ className, ...props }: Omit<React.ComponentProps<"p">, "children"> & { children?: React.ReactNode }) {
  return <DialogDescriptionBase className={cn("type-body text-text-muted", className)} {...props} />;
}
