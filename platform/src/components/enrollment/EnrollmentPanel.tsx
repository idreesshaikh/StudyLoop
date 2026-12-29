import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Ellipsis } from "lucide-react";
import { GUIDE } from "@/lib/guide";
import { api, type EnrollmentTokenView, type StudySummary, type ToggleCatalogEntry } from "@/lib/api";
import { studyApi, type StudyStatusDoc } from "@/lib/studyApi";
import { plannerApi, type AuditResult, type SessionDecision } from "@/lib/plannerApi";
import { firstToLookAt, studySessions } from "@/lib/studySessions";
import { count, inclusionOf, isDecided, isRunning, reviewSession } from "@/lib/sessionReview";
import { announce } from "@/lib/announce";
import { timeLabel, whenLabel } from "@/lib/dates";
import { EXTENSION_NAME, EXTENSION_RELEASES_URL, onlyOnThisComputer } from "@/lib/extension";
import { isMissingProtocolError, plainErrorMessage, upperFirst } from "@/lib/uiText";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { ActionError, Loading, Notice } from "@/components/ui/notice";
import { Surface } from "@/components/shell/Surface";
import { EmptyState } from "@/components/shell/EmptyState";
import { NoProtocol } from "@/components/shell/NoProtocol";
import { PageHeader } from "@/components/shell/PageHeader";
import { SPLIT, SplitView } from "@/components/shell/SplitView";
import { ImportRecordings } from "./ImportRecordings";
import { SessionList } from "./SessionList";
import { SessionPane, type DecisionDraft } from "./SessionPane";
import { useLiveSessions } from "./useLiveSessions";
import { MintDialog } from "./MintDialog";
import { CaptureForNewLinks } from "./CaptureSettings";
import { CopyInvitation } from "./CopyInvitation";
import { LinkMenu } from "./LinkMenu";
import { useUrlState } from "@/lib/useUrlState";
import { saveFile } from "./clipboard";
import { byParticipant, linksCsv, shareable, statusLabel } from "./roster";

const POLL_MS = 15_000;

/** Where a participant gets the extension. */
const Extension = () => (
  <a href={EXTENSION_RELEASES_URL} target="_blank" rel="noreferrer" className="link">
    {EXTENSION_NAME}
  </a>
);

/** Whether this is StudyLoop's own app, with StudyGaze installed beside it: the app says so (desktop/main.cjs). */
const HANDS_OVER = navigator.userAgent.includes("StudyGaze");

/** The next step of a study that StudyGaze records on its own: it only needs the study. */
function StudyFile({ studyId }: { studyId: string }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const save = async () => {
    setBusy(true);
    setError("");
    try {
      await studyApi.download(studyId, "study-file");
      announce("Study file downloaded");
    } catch (e) {
      setError(plainErrorMessage(e, "The study file couldn’t be downloaded. Try again."));
    }
    setBusy(false);
  };
  if (HANDS_OVER) {
    const from = `${location.origin}/studies/${encodeURIComponent(studyId)}`;
    return <Button onClick={() => location.assign(`studygaze://study?from=${encodeURIComponent(from)}`)}>Record in StudyGaze</Button>;
  }
  return (
    <div className="relative flex justify-center">
      <Button busy={busy} onClick={() => void save()}>Download study file</Button>
      {/* Out of the flow, so it moves nothing. */}
      <ActionError className="absolute top-full mt-2 w-80">{error}</ActionError>
    </div>
  );
}

/* Run: every session of the study in a list, and the chosen one beside it.
 * A failed refresh keeps what is on screen. */
export function EnrollmentPanel({
  studyId,
  active = true,
  hasProtocol,
}: {
  studyId: string;
  /** Whether this section is on screen; it stays mounted while it is not. */
  active?: boolean;
  hasProtocol: boolean;
}) {
  const [links, setLinks] = useState<EnrollmentTokenView[] | null>(null);
  const [loadError, setLoadError] = useState("");
  const [updatedAt, setUpdatedAt] = useState<Date | null>(null);
  const [retrying, setRetrying] = useState(false);
  const [noProtocol, setNoProtocol] = useState(false);
  const [catalog, setCatalog] = useState<ToggleCatalogEntry[]>([]);
  const [status, setStatus] = useState<StudyStatusDoc | null>(null);
  const [statusError, setStatusError] = useState("");
  const [decisions, setDecisions] = useState<Record<string, SessionDecision>>({});
  /** The protocol's conditions without AI, and what the check for AI use found in their sessions. */
  const [controlConditions, setControlConditions] = useState<string[]>([]);
  const [audit, setAudit] = useState<AuditResult | null>(null);
  const [auditError, setAuditError] = useState("");
  const [auditTry, setAuditTry] = useState(0);
  /** Half-written decisions, per session: opening another one never loses them. */
  const [drafts, setDrafts] = useState<Record<string, DecisionDraft | undefined>>({});
  const [draftState, setDraftState] = useState<StudySummary["draftState"]>();
  const [chosen, setChosen] = useState<string | null>(null);
  /** On a phone the list and the session take turns. */
  const [reading, setReading] = useState(false);
  const [settingCapture, setSettingCapture] = useState(false);
  /** Each link's status at the last answer, to say a new connection once. */
  const statuses = useRef<Map<string, string> | null>(null);

  /** Nobody can take part in the example study, so nothing can be added to it. */
  const example = Boolean(status?.syntheticExample);

  const load = useCallback(async () => {
    if (!hasProtocol) return;
    try {
      const list = await api.listEnrollmentTokens(studyId);
      const before = statuses.current;
      if (before) {
        const joined = list.filter(
          (row) => before.get(row.id) === "unredeemed" && (row.status === "paired" || row.status === "streaming"),
        );
        if (joined.length) announce(joined.map((row) => `${row.participantId} connected.`).join(" "));
      }
      statuses.current = new Map(list.map((row) => [row.id, row.status]));
      setLinks(list);
      setLoadError("");
      setNoProtocol(false);
      setUpdatedAt(new Date());
    } catch (e) {
      if (isMissingProtocolError(e)) setNoProtocol(true);
      else setLoadError(plainErrorMessage(e, "Check your connection and try again."));
    }
  }, [studyId, hasProtocol]);

  const loadStatus = useCallback(
    () =>
      studyApi
        .status(studyId)
        .then((doc) => {
          setStatus(doc);
          setStatusError("");
        }, (e: unknown) => setStatusError(plainErrorMessage(e, "Check your connection and try again."))),
    [studyId],
  );

  /* What was recorded, what the researcher decided about it, the capture settings, and whether the draft moved on
   * since it was applied. */
  const loadContext = useCallback(async () => {
    if (!hasProtocol) return;
    await Promise.all([
      api.toggleCatalog(studyId).then(setCatalog, () => {}),
      loadStatus(),
      api.studySummary(studyId).then((summary) => setDraftState(summary.draftState), () => {}),
      plannerApi.load(studyId).then((plan) => {
        setDecisions(plan.decisions ?? {});
        setControlConditions(plan.protocol.controlConditions ?? []);
      }, () => {}),
    ]);
  }, [studyId, hasProtocol, loadStatus]);

  // On first show and on every return to the section.
  useEffect(() => {
    if (!active) return;
    void load();
    void loadContext();
  }, [active, load, loadContext]);

  // StudyGaze sends its sessions while this window waits behind it.
  useEffect(() => {
    if (!active || !HANDS_OVER) return;
    const back = () => void Promise.all([load(), loadStatus()]);
    addEventListener("focus", back);
    return () => removeEventListener("focus", back);
  }, [active, load, loadStatus]);

  /* Sessions without AI are checked for signs of it, once per change to them or to the conditions. */
  const toCheck = useMemo(
    () =>
      JSON.stringify([
        controlConditions,
        (status?.sessions ?? [])
          .filter((s) => !s.recorder && controlConditions.includes(s.condition))
          .map((s) => [s.sessionId, s.events, s.missingEvents, s.ended]),
      ]),
    [controlConditions, status],
  );
  useEffect(() => {
    if (!active || (JSON.parse(toCheck) as unknown[][])[1].length === 0) return;
    let live = true;
    plannerApi.audit(studyId).then(
      (result) => {
        if (!live) return;
        setAudit(result);
        setAuditError("");
      },
      (e: unknown) => live && setAuditError(plainErrorMessage(e, "Check your connection and try again.")),
    );
    return () => {
      live = false;
    };
  }, [active, studyId, toCheck, auditTry]);

  // Statuses change while a study runs. Not while the section is hidden.
  useEffect(() => {
    if (!active || !hasProtocol || noProtocol) return;
    const timer = setInterval(() => void load(), POLL_MS);
    return () => clearInterval(timer);
  }, [active, hasProtocol, noProtocol, load]);
  const live = useLiveSessions(studyId, active && Boolean(status), () => void loadStatus());

  const sorted = useMemo(() => [...(links ?? [])].sort(byParticipant), [links]);
  const producers = useMemo(
    () => Object.fromEntries(Object.entries(status?.producers ?? {}).map(([id, p]) => [id, p.state])),
    [status],
  );
  const reviews = useMemo(() => {
    const assessments = new Map(audit?.sessions.map((entry) => [entry.sessionId, entry]));
    return new Map(
      (status?.sessions ?? []).map((session) => [
        session.sessionId,
        reviewSession(session, {
          status,
          // Read under other conditions than the protocol's, an answer says nothing here.
          assessment: controlConditions.includes(session.condition) ? assessments.get(session.sessionId) : undefined,
          controlConditions,
          checked: audit !== null,
        }),
      ]),
    );
  }, [status, audit, controlConditions]);
  const study = useMemo(
    () =>
      studySessions({
        links: sorted,
        stillToCome: status?.stillToCome,
        sessions: status?.sessions ?? [],
        plannedParticipants: status?.plannedParticipants,
        sessionsEach: status?.plannedSessionsPerParticipant,
        isRunning: (session) => isRunning(session, status),
        // Once the researcher has decided, there is nothing left to look at.
        problemOf: (session) => (isDecided(decisions[session.sessionId]) ? "" : (reviews.get(session.sessionId)?.look ?? "")),
        isExcluded: (session) => decisions[session.sessionId]?.decision === "exclude",
      }),
    [sorted, status, decisions, reviews],
  );
  // Data asks for a recording in the address: open it once, on a phone in place of the list.
  const [asked, setAsked] = useUrlState<string>("session", "");
  const answer = asked ? study.rows.find((row) => row.session?.sessionId === asked)?.key : undefined;
  const first = status && links ? firstToLookAt(study) : undefined;
  const open = study.rows.find((row) => row.key === (answer ?? chosen)) ?? first;
  // Chosen once: what turns up later never takes the place of the session being read.
  useEffect(() => {
    if (!chosen && first) setChosen(first.key);
  }, [chosen, first]);
  useEffect(() => {
    if (!active || !answer) return;
    setChosen(answer);
    setReading(true);
    setAsked("");
  }, [active, answer, setAsked]);

  const refresh = () => Promise.all([load(), loadContext()]);
  const retry = async () => {
    setRetrying(true);
    await refresh();
    setRetrying(false);
  };

  if (!hasProtocol || noProtocol) {
    return (
      <NoProtocol page="Run" line="Apply a protocol to invite participants." />
    );
  }

  const failed = (!links && loadError) || (!status && statusError);
  if (failed || !links || !status) {
    return (
      <Surface label="Run">
        <PageHeader title="Sessions" note="" />
        {failed ? (
          <Notice kind="problem" onRetry={() => void retry()} retrying={retrying}>The sessions couldn’t be loaded. {failed}</Notice>
        ) : (
          /* The list's own frame, so the page doesn't jump when the sessions arrive. */
          <div className={SPLIT}>
            <Loading className="px-5 py-4">Loading sessions…</Loading>
          </div>
        )}
      </Surface>
    );
  }

  const unused = sorted.filter(shareable);
  const compared = status.conditions.length > 1;
  /** Participants join with a link. Otherwise StudyGaze records them, and its exports bring them along. */
  const linked = status.givesLinks !== false;
  const hasCapture = linked && catalog.length > 0;
  const { attention } = study;
  const nextProblem = () => {
    const next = attention[(attention.findIndex((row) => row.key === open?.key) + 1) % attention.length];
    setChosen(next.key);
    setReading(true);
  };
  const download = () => {
    saveFile(`${studyId}-unused-links.csv`, linksCsv(unused));
    announce(`${count(unused.length, "unused link")} downloaded`);
  };

  /** What starts a study StudyGaze records, until its first sessions are here. */
  const toStart = !linked && !sorted.length && (HANDS_OVER ? "The study opens in StudyGaze with everything planned here. “Send to StudyLoop” there brings its sessions back." : (
    <>
      Open the study file in{" "}
      <a href={`${GUIDE}platform/record-with-studygaze/`} target="_blank" rel="noreferrer" className="link">StudyGaze</a>{" "}
      and record there. Then import its export here.
    </>
  ));

  const session = open?.session;
  /** Who gets one of several conditions or groups gets it in StudyGaze, when they come. */
  const groups = Boolean(status.existingGroups?.length);
  const place = !open || !compared ? "" : status.conditions.includes(open.condition) ? " and condition"
    : `. It ${groups ? "asks for" : "draws"} their ${groups || open.condition ? "group" : "condition"}`;
  const planned = open && (
    <EmptyState
      className="flex-1 justify-center py-8"
      title={open.state === "deleted" ? "Data deleted" : open.state === "gone" ? "Won’t be recorded" : "Not recorded yet"}
      headingLevel={4}
      line={
        open.state === "deleted"
          ? `${upperFirst(whenLabel(open.link!.dataDeletedAt))}. StudyLoop only keeps that ${open.participantId} took part.`
          : open.state === "gone"
          ? linked ? `The link is ${statusLabel(open.link!.status).toLowerCase()}. Data already here stays in the study.` : "Data already here stays in the study."
          : !linked
            ? toStart || `Run it in StudyGaze under this ID${place}${place.startsWith(".") ? ". Then" : ", then"} ${HANDS_OVER ? "choose “Send to StudyLoop” there" : "import its export here"}.`
            : open.link && shareable(open.link)
              ? (
                <>
                  The invitation says how to install <Extension />. Nothing is recorded before they consent.
                  {onlyOnThisComputer(open.link.connectionString!) && " The link only works on this computer: to invite others, run StudyLoop at an address they can reach."}
                </>
              )
              : "Connected. It appears here as soon as the participant starts."
      }
      action={open.state === "deleted" ? undefined : linked ? open.link && shareable(open.link) && <CopyInvitation key={open.link.id} link={open.link} /> : toStart && <StudyFile studyId={studyId} />}
    />
  );

  return (
    <Surface label="Run">
      <PageHeader
        title={`${study.recorded} of ${study.total} sessions recorded`}
        note={
          <>
            {attention.length > 0 ? (
              <button type="button" className="link" onClick={nextProblem}>
                {attention.length === 1 ? "1 needs a look" : `${attention.length} need a look`}
              </button>
            ) : study.recorded > 0 && <span>Nothing needs a look</span>}
            {study.excluded > 0 && <span>{study.excluded} excluded</span>}
            {example && <span>The example takes no new participants.</span>}
            {loadError ? (
              <span role="status">
                Couldn’t be refreshed{updatedAt ? `, last updated ${timeLabel(updatedAt)}` : ""}.{" "}
                <button type="button" className="link" onClick={() => void retry()}>Try again</button>
              </span>
            ) : live.failed && <span role="status">Can’t check for running sessions right now.</span>}
          </>
        }
        actions={
          <>
            {linked ? (
              <>
                <ImportRecordings studyId={studyId} disabled={example} onImported={() => void loadContext()} />
                <DropdownMenu>
                  <DropdownMenuTrigger asChild>
                    <Button variant="secondary" size="icon" disabled={example} aria-label="More for links" title="More"><Ellipsis aria-hidden /></Button>
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="end">
                    {hasCapture && <DropdownMenuItem onSelect={() => setSettingCapture(true)}>Capture for new links…</DropdownMenuItem>}
                    <DropdownMenuItem disabled={!unused.length} onSelect={download}>Download unused links</DropdownMenuItem>
                  </DropdownMenuContent>
                </DropdownMenu>
                <MintDialog
                  studyId={studyId}
                  sessionsEach={status.plannedSessionsPerParticipant ?? 0}
                  groups={status.existingGroups?.length ? status.existingGroups : null}
                  changed={draftState === "changed"}
                  disabled={example}
                  onMinted={() => void refresh()}
                />
              </>
            ) : (
              <>
                <ImportRecordings studyId={studyId} primary={!toStart && !HANDS_OVER} onImported={() => void refresh()} />
                {HANDS_OVER && !toStart && <StudyFile studyId={studyId} />}
              </>
            )}
          </>
        }
      />

      {open ? (
        <SplitView
          listName="Sessions"
          reading={reading || Boolean(answer)}
          onBack={() => setReading(false)}
          list={
            <SessionList
              rows={study.rows}
              compared={compared}
              selected={open.key}
              onSelect={(row) => {
                setChosen(row.key);
                setReading(true);
              }}
              onFound={(row) => setChosen(row.key)}
            />
          }
        >
          <SessionPane
            studyId={studyId}
            row={open}
            compared={compared}
            review={session && reviews.get(session.sessionId)}
            live={session && live.sessions.get(session.sessionId)}
            audit={audit}
            auditError={session && !session.recorder && controlConditions.includes(session.condition) ? auditError : ""}
            onRetryAudit={() => setAuditTry((n) => n + 1)}
            decision={session && decisions[session.sessionId]}
            draft={session && drafts[session.sessionId]}
            others={study.rows.flatMap((row) => {
              const other = row.participantId === open.participantId && row.session?.sessionId;
              return other && other !== session?.sessionId && !["exclude", "pilot"].includes(inclusionOf(decisions[other])) ? [other] : [];
            })}
            canImport={!example}
            menu={open.link && (
              <LinkMenu
                key={open.link.id}
                studyId={studyId}
                link={open.link}
                linked={linked}
                expected={study.rows.some((row) => row.link?.id === open.link!.id && row.state === "planned")}
                recorded={study.rows.some((row) => row.participantId === open.participantId && row.session)}
                canMint={!example}
                catalog={catalog}
                onChanged={() => void refresh()}
              />
            )}
            planned={planned}
            onDraft={(draft) => setDrafts((all) => ({ ...all, [session!.sessionId]: draft }))}
            onDecided={(id, next) => setDecisions((all) => ({ ...all, [id]: next }))}
            onImported={() => void loadContext()}
          />
        </SplitView>
      ) : (
        <div className="sheet grid md:h-[var(--split-h)]">
          <EmptyState
            className="justify-center"
            headingLevel={3}
            title={linked ? "No participants yet" : "No sessions yet"}
            action={toStart && <StudyFile studyId={studyId} />}
            line={linked
              ? <>Create one link per participant, then send each their own invitation. It has the steps to install <Extension /> and their link. Nothing is recorded until they agree.</>
              : toStart}
          />
        </div>
      )}

      {hasCapture && (
        <CaptureForNewLinks
          studyId={studyId}
          catalog={catalog}
          producers={producers}
          open={settingCapture}
          onClose={() => setSettingCapture(false)}
          onChanged={loadContext}
        />
      )}
    </Surface>
  );
}
