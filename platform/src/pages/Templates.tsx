import { Fragment, useEffect, useState, type ReactNode } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { PlanRows } from "@/components/conversation/PlanPanel";
import { PageHeader } from "@/components/shell/PageHeader";
import { Button } from "@/components/ui/button";
import { Dialog, DialogBody, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { ActionError, Loading, Notice } from "@/components/ui/notice";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth.tsx";
import { cn } from "@/lib/cn";
import { planRows, type PlanRow } from "@/lib/protocolFormat";
import { signInHref } from "@/lib/returnTo";
import { browserNameStore, rememberStudyName } from "@/lib/studyNames";
import { templatesApi, type Design } from "@/lib/templatesApi";
import { plainErrorMessage } from "@/lib/uiText";

/** What a design settles. The rest of the plan is the researcher's to change. */
const SETTLED = ["design", "participants", "main", "measures", "visit", "recorded"];

const settled = (design: Design): PlanRow[] => planRows(design.protocol).filter((row) => SETTLED.includes(row.id));
const people = (design: Design) => settled(design).find((row) => row.id === "participants")?.values[0]?.texts[0];

/** The study designs to start from, by what a researcher wants to compare or see. */
export function Templates() {
  const [designs, setDesigns] = useState<Design[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [open, setOpen] = useState<Design | null>(null);
  const [starting, setStarting] = useState<string | null>(null);
  // Which design couldn't be used, and why: it stands beside its own button.
  const [failed, setFailed] = useState<{ id: string; why: string } | null>(null);

  const { hasCredential } = useAuth();
  const navigate = useNavigate();
  const { pathname, search } = useLocation();
  const signInTo = hasCredential ? null : signInHref(pathname + search);

  useEffect(() => {
    let active = true;
    templatesApi.list()
      .then((found) => { if (active) setDesigns(found); })
      .catch((e) => { if (active) setLoadError(plainErrorMessage(e, "Try again in a moment.")); });
    return () => { active = false; };
  }, [attempt]);

  async function start(design: Design) {
    if (starting) return;
    setStarting(design.id);
    setFailed(null);
    try {
      const study = await api.createStudy(design.title, design.protocol);
      rememberStudyName(browserNameStore(), study.id, design.title);
      // A draft to review and apply, not yet the study's protocol.
      navigate(`/studies/${encodeURIComponent(study.id)}?tab=protocol`);
    } catch (e) {
      setFailed({ id: design.id, why: plainErrorMessage(e, "This study couldn’t be started. Try again.") });
      setStarting(null);
    }
  }

  const action = (design: Design) => ({
    signInTo,
    canUse: starting === null || starting === design.id,
    busy: starting === design.id,
    error: failed?.id === design.id ? failed.why : null,
    onUse: () => void start(design),
  });

  return (
    <div className="mx-auto flex max-w-work flex-col gap-section p-gutter">
      <PageHeader level={1} title="Templates" />

      {loadError && (
        <Notice kind="problem" onRetry={() => { setLoadError(null); setAttempt((n) => n + 1); }}>
          Templates couldn’t be loaded. {loadError}
        </Notice>
      )}
      {!designs && !loadError && <Loading>Loading templates…</Loading>}

      {[...new Set(designs?.map((design) => design.section))].map((section) => (
        <section key={section} className="flex flex-col gap-2">
          <h2 className="type-section text-text">{section}</h2>
          <ul aria-label={section} className="-mx-4 flex flex-col">
            {designs?.filter((design) => design.section === section).map((design) => (
              <DesignRow key={design.id} design={design} onOpen={() => { setFailed(null); setOpen(design); }} {...action(design)} />
            ))}
          </ul>
        </section>
      ))}

      {open && <DesignDetails design={open} onClose={() => setOpen(null)} {...action(open)} />}
    </div>
  );
}

interface Use {
  /** Where to sign in, when no one is signed in. */
  signInTo: string | null;
  canUse: boolean;
  busy: boolean;
  /** Why it couldn't be used. */
  error: string | null;
  onUse: () => void;
}

/* The title opens the details from anywhere in the row. The button waits for the pointer or
 * the keyboard, so a page of designs isn't a page of buttons. */
function DesignRow({ design, onOpen, error, ...use }: Use & { design: Design; onOpen: () => void }) {
  return (
    <li className="group relative flex flex-wrap items-center gap-x-6 gap-y-2 rounded-plate px-4 py-3 hover:bg-surface">
      <div className="flex min-w-0 flex-1 basis-60 flex-col gap-0.5">
        <h3 className="type-body font-medium text-text">
          <button type="button" onClick={onOpen} className="text-left after:absolute after:inset-0 after:rounded-plate after:content-['']">
            {design.title}
          </button>
        </h3>
        {/* Why it couldn't be used takes the line's place, so the rows below stay put. */}
        <div className="grid type-note text-text-muted *:[grid-area:1/1]">
          <p className={cn(error && "invisible")}>{design.line}</p>
          <ActionError>{error}</ActionError>
        </div>
      </div>
      <p className="row-under whitespace-nowrap type-note text-text-muted">{people(design)}</p>
      <UseButton title={design.title} {...use} />
    </li>
  );
}

function UseButton({ title, signInTo, canUse, busy, onUse }: Omit<Use, "error"> & { title: string }) {
  if (signInTo)
    return (
      <Button asChild size="sm" variant="secondary" className="row-action row-over">
        <Link to={signInTo}>Sign in to use</Link>
      </Button>
    );
  return (
    <Button size="sm" variant="secondary" className="row-action row-over" aria-label={`Use this template: ${title}`} disabled={!canUse} busy={busy} onClick={onUse}>
      Use this template
    </Button>
  );
}

/* When a design fits, what it settles, and its main risk. */
function DesignDetails({ design, onClose, signInTo, canUse, busy, error, onUse }: Use & { design: Design; onClose: () => void }) {
  return (
    <Dialog open onOpenChange={onClose}>
      <DialogContent wide>
        <DialogHeader>
          <DialogTitle>{design.title}</DialogTitle>
          <DialogDescription>{design.line}</DialogDescription>
        </DialogHeader>
        <DialogBody className="flex flex-col gap-6">
          <Part heading="Use it when">{design.use}</Part>
          <PlanRows rows={settled(design)} wide />
          <Part heading="Watch out for">
            {design.watch}{" "}
            <span className="text-text-muted">
              ({design.papers.map(({ name, url }, i) => (
                <Fragment key={url}>
                  {i > 0 && ", "}
                  <a className="link" href={url} target="_blank" rel="noreferrer">{name}</a>
                </Fragment>
              ))})
            </span>
          </Part>
        </DialogBody>
        <DialogFooter error={error}>
          <Button type="button" variant="secondary" onClick={onClose}>Close</Button>
          {signInTo ? (
            <Button asChild><Link to={signInTo}>Sign in to use</Link></Button>
          ) : (
            <Button type="button" disabled={!canUse} busy={busy} onClick={onUse}>Use this template</Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function Part({ heading, children }: { heading: string; children: ReactNode }) {
  return (
    <section className="flex flex-col gap-1">
      <h3 className="type-label font-semibold text-text">{heading}</h3>
      <p className="max-w-reading type-body text-text">{children}</p>
    </section>
  );
}
