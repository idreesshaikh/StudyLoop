import { useCallback, useEffect, useEffectEvent, useLayoutEffect, useMemo, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { Link, useSearchParams } from "react-router-dom";
import { ArrowDown, Send, Square } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Loading, Notice } from "@/components/ui/notice";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { announce } from "@/lib/announce";
import type { StudySummary } from "@/lib/api";
import { cn } from "@/lib/cn";
import { conversationApi, newRequestId, type CompileResult } from "@/lib/conversationApi";
import { ApiError } from "@/lib/http";
import { readRail, writeRail, type RailId } from "@/lib/panels";
import { asRecord, planRows } from "@/lib/protocolFormat";
import { replyAnnouncement } from "@/lib/replyText";
import { studyApi } from "@/lib/studyApi";
import type { PlanChange, Turn } from "@/lib/types";
import { plainErrorMessage } from "@/lib/uiText";
import { ChatTurn } from "./ChatTurn";
import { ConversationStart, ProtocolStart } from "./ConversationStart";
import { EvidenceDialog } from "./EvidencePanel";
import { FinishReview } from "./FinishReview";
import { ManualProtocolDialog } from "./ManualProtocolDialog";
import { PlanPanel } from "./PlanPanel";
import { SimilarStudies } from "./SimilarStudies";
import { StreamingReply, type IncomingReply } from "./StreamingReply";
import { useThreadScroll } from "./useThreadScroll";

/* The message being written survives a reload or a trip to another page, per
 * study, until it is sent. sessionStorage: it belongs to this tab only. */
const composerKey = (studyId: string) => `studyloop.composer.${studyId}`;
function readComposer(studyId: string): string {
  try {
    return sessionStorage.getItem(composerKey(studyId)) ?? "";
  } catch {
    return "";
  }
}
function writeComposer(studyId: string, text: string): void {
  try {
    if (text.trim()) sessionStorage.setItem(composerKey(studyId), text);
    else sessionStorage.removeItem(composerKey(studyId));
  } catch {
    /* Storage denied: the message still works, it just won't survive a reload. */
  }
}

/** Where the draft stands against the applied protocol (study summary). */
type DraftState = NonNullable<StudySummary["draftState"]>;
const DRAFT_STATUS: Record<DraftState, string> = {
  none: "",
  draft: "Not applied",
  applied: "Applied",
  changed: "Changes not applied",
};

const BESIDE: { value: RailId; label: string }[] = [
  { value: "protocol", label: "Protocol" },
  { value: "similar", label: "Similar studies" },
];

type Note = {
  text: string;
  kind: "note" | "problem" | "offline";
  /** What its Try again does. */
  retry?: "send" | "connection" | "draft";
  /** The language model failed, so leads to where another can be connected. */
  settings?: boolean;
};

const NO_DRAFT: Note = { text: "The protocol couldn’t be brought up to date.", kind: "offline", retry: "draft" };

/** Protocol: the conversation, and beside it the plan it makes. */
export function ConversationView({
  studyId = "study",
  onProtocolChanged,
  summary,
}: {
  studyId?: string;
  /** Called after anything that may change the study summary, so its draft state stays true. */
  onProtocolChanged?: () => void;
  /** The study's name, which the protocol form edits, and where its draft
   * stands. A new object each time StudyHome has loaded it. */
  summary?: StudySummary;
}) {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [draft, setDraft] = useState<CompileResult | null>(null);
  const [load, setLoad] = useState<"loading" | "ready" | "failed">("loading");
  const [loadAttempt, setLoadAttempt] = useState(0);
  const [assistantAvailable, setAssistantAvailable] = useState(true);
  /* The server answers. Without it the page can be read but not changed. */
  const [live, setLive] = useState(true);
  const [input, setInput] = useState(() => readComposer(studyId));
  const [streaming, setStreaming] = useState(false);
  const [checking, setChecking] = useState(false);
  const [note, setNoteState] = useState<Note | null>(null);
  const [rail, setRail] = useState<RailId>(() => readRail(studyId));
  /* Without room for both, the chat or what stands beside it. */
  const [chatShown, setChatShown] = useState(true);
  const [added, setAdded] = useState<ReadonlySet<string>>(new Set());
  const [review, setReview] = useState<"closed" | "open" | "applying" | "applied">("closed");
  const [applyError, setApplyError] = useState<string | null>(null);
  const [formOpen, setFormOpen] = useState(false);
  /* A field the form should open on (the review's "fix this" links). */
  const [formField, setFormField] = useState<string | undefined>();
  const [evidenceOpen, setEvidenceOpen] = useState(false);
  /* What was done here since the summary was loaded, so the header never lags behind it. */
  const [sinceSummary, setSinceSummary] = useState<"changed" | "applied" | null>(null);

  const composer = useRef<HTMLTextAreaElement>(null);
  const restoreComposerFocus = useRef(false);
  const incoming = useRef<IncomingReply>(null);
  const sending = useRef<{ text: string; id: string; pendingId: string; controller: AbortController } | null>(null);
  /* The last message that failed or was stopped. Sending the same text again reuses its
   * id, so the server recognises it. `inBox`: its text went back into the message box. */
  const failed = useRef<{ text: string; id: string; inBox: boolean } | null>(null);
  const draftRequest = useRef(0);
  const reviewAfterSave = useRef(false);

  const studyPath = `/studies/${encodeURIComponent(studyId)}?tab=protocol`;
  const loading = load === "loading" && loadAttempt === 0;
  /* What the form and the other pages write here is a record. It becomes a
   * conversation once someone sends a message. */
  const talked = turns.some((turn, index) => turn.source !== "scripted" && turns[index + 1]?.source !== "scripted");
  const welcome = load === "ready" && !talked;
  const scroll = useThreadScroll(talked, [turns, streaming]);

  /* A note that is only visible is also said once; a problem announces itself. */
  const setNote = useCallback((next: Note | null) => {
    setNoteState(next);
    if (next && next.kind !== "problem") announce(next.text);
  }, []);

  useEffect(() => () => sending.current?.controller.abort(), []);
  // The form lists the measures. Here before it opens, they don't push its sections down.
  useEffect(() => void conversationApi.measureCatalog().catch(() => {}), []);
  useEffect(() => writeComposer(studyId, input), [studyId, input]);

  // Grows with the text, capped so a long message scrolls instead of pushing Send off-screen.
  useEffect(() => {
    const el = composer.current;
    if (!el) return;
    el.style.height = "auto";
    if (el.value) el.style.height = `${Math.min(el.scrollHeight, el.ownerDocument.documentElement.clientHeight / 4 + 64)}px`;
  }, [input, welcome]);

  useEffect(() => {
    let cancelled = false;
    /* Together, so the page appears once, as it will stay. */
    Promise.all([conversationApi.get(studyId), conversationApi.compile(studyId).catch(() => null)]).then(([conversation, compiled]) => {
      if (cancelled) return;
      flushSync(() => {
        setAssistantAvailable(conversation.assistantAvailable);
        setTurns(conversation.turns);
        setDraft(compiled);
        setLive(true);
        setLoad("ready");
        if (!compiled) setNote(NO_DRAFT);
      });
      if (loadAttempt > 0) {
        /* Try again worked: the button that had focus is gone. */
        if (!document.activeElement || document.activeElement === document.body) (composer.current ?? scroll.thread.current)?.focus({ preventScroll: true });
        announce("Conversation loaded.");
      }
    }).catch(() => {
      if (cancelled) return;
      setLive(false);
      setLoad("failed");
    });
    return () => { cancelled = true; };
  }, [studyId, loadAttempt, scroll.thread, setNote]);

  const rows = useMemo(() => planRows(draft?.protocol ?? {}, draft?.suggested), [draft]);
  const similar = useMemo(() => turns.findLast((turn) => turn.similar.length)?.similar ?? [], [turns]);
  const reply = turns.findLast((turn) => turn.role === "platform");
  const lastMessage = turns.findLast((turn) => turn.role === "researcher");
  /* Each change holds the whole plan, so only the latest can be undone. */
  const latestChange = turns.findLast((turn) => turn.change)?.turnId;

  async function reloadConversation() {
    const conversation = await conversationApi.get(studyId);
    setTurns(conversation.turns);
    setAssistantAvailable(conversation.assistantAvailable);
    return conversation.turns;
  }

  /** The draft as the server now builds it. */
  async function refreshDraft() {
    const request = ++draftRequest.current;
    setChecking(true);
    try {
      const compiled = await conversationApi.compile(studyId);
      if (request === draftRequest.current) setDraft(compiled);
    } catch {
      if (request === draftRequest.current) setNote(NO_DRAFT);
    }
    if (request === draftRequest.current) setChecking(false);
  }

  /** The draft moved on: never let anything still say that it is applied. */
  async function draftChanged(compiled?: CompileResult) {
    setSinceSummary("changed");
    if (compiled) setDraft(compiled);
    else await refreshDraft();
    onProtocolChanged?.();
  }
  useEffect(() => setSinceSummary(null), [summary]);

  function send(text = input.trim()) {
    if (!text || sending.current || load !== "ready") return;
    restoreComposerFocus.current = true;
    void sendMessage(text);
  }

  async function sendMessage(text: string) {
    setNote(null);
    const request = {
      text,
      id: failed.current?.text === text ? failed.current.id : newRequestId(),
      pendingId: newRequestId(),
      controller: new AbortController(),
    };
    failed.current = null;
    sending.current = request;
    // The message shows at once; the reply brings it back as the server stored it.
    setTurns((current) => [...current, { turnId: request.pendingId, role: "researcher", text, questions: [], similar: [] }]);
    setInput((current) => (current.trim() === text ? "" : current));
    setStreaming(true);
    scroll.showExchange();
    try {
      const stored = await conversationApi.sendTurn(studyId, text, {
        requestId: request.id,
        signal: request.controller.signal,
        onStage: (stage) => incoming.current?.stage(stage),
        onText: (fragment) => incoming.current?.add(fragment),
      });
      if (sending.current !== request) return;
      const answer = stored[1];
      setLive(true);
      setTurns((current) => [...current.filter((turn) => turn.turnId !== request.pendingId && !stored.some((next) => next.turnId === turn.turnId)), ...stored]);
      announce(replyAnnouncement(answer));
      void (answer.change ? draftChanged() : refreshDraft());
    } catch (error) {
      if (sending.current !== request) return;
      takeBack(request);
      if (error instanceof ApiError) {
        setLive(true);
        setNote({ text: plainErrorMessage(error, "Your message couldn’t be sent."), kind: "problem", retry: "send", settings: error.status === 503 });
      } else void recover(text);
    } finally {
      if (sending.current === request) {
        sending.current = null;
        setStreaming(false);
      }
    }
  }

  /** An unanswered message leaves the thread and returns to the box, unless something else is being written there. */
  function takeBack({ text, id, pendingId }: { text: string; id: string; pendingId: string }) {
    const inBox = !(composer.current?.value ?? "").trim();
    failed.current = { text, id, inBox };
    setTurns((current) => current.filter((turn) => turn.turnId !== pendingId));
    if (inBox) setInput(text);
  }
  const whereItWent = () => (failed.current?.inBox ? "Your message is back in the box." : "What you are writing is still in the box.");

  /* A reply stream that breaks is not proof the server is gone. Ask it: if it
   * answers, everything stays usable (and a reply it saved after all appears);
   * only if it doesn't does the page become read-only. */
  async function recover(text: string) {
    try {
      const before = turns.length;
      const saved = await reloadConversation();
      setLive(true);
      if (saved.length > before && saved.some((turn) => turn.role === "researcher" && turn.text === text)) {
        failed.current = null;
        setInput((current) => (current.trim() === text ? "" : current));
        setNote({ text: "The connection dropped, but the reply was saved.", kind: "note" });
        void draftChanged();
        return;
      }
      setNote({ text: `The reply was interrupted. ${whereItWent()}`, kind: "offline", retry: "send" });
    } catch {
      setLive(false);
      setNote({ text: `StudyLoop isn’t responding. ${whereItWent()}`, kind: "offline", retry: "connection" });
    }
  }

  async function retry(what: NonNullable<Note["retry"]>) {
    if (what === "draft") {
      setNote(null);
      return refreshDraft();
    }
    if (what === "send") {
      /* The box holds the failed message, perhaps edited since, unless it was
       * keeping other text or has been cleared. */
      const last = failed.current;
      return send(last && (!last.inBox || !input.trim()) ? last.text : undefined);
    }
    try {
      const saved = await reloadConversation();
      setLive(true);
      const last = failed.current;
      const lost = last && !last.inBox && !saved.some((turn) => turn.role === "researcher" && turn.text === last.text);
      setNote(lost ? { text: "Connected again. Your answer wasn’t sent.", kind: "note", retry: "send" } : { text: "Connected again.", kind: "note" });
      composer.current?.focus({ preventScroll: true });
    } catch {
      setNote({ text: "StudyLoop still isn’t responding. Try again in a moment.", kind: "offline", retry: "connection" });
    }
  }

  function stopReply() {
    const request = sending.current;
    if (!request) return;
    sending.current = null;
    request.controller.abort();
    flushSync(() => {
      takeBack(request);
      setStreaming(false);
      setNote({ text: `Stopped. ${whereItWent()}`, kind: "note" });
    });
    /* Stop turns back into Send in place; the text to edit is in the composer. */
    composer.current?.focus({ preventScroll: true });
  }

  async function undo({ moveId, undone }: PlanChange) {
    const show = (state: boolean) =>
      setTurns((current) => current.map((turn) => (turn.change?.moveId === moveId ? { ...turn, change: { ...turn.change, undone: state } } : turn)));
    show(!undone);
    try {
      await conversationApi.setUndone(studyId, moveId, !undone);
    } catch (error) {
      show(undone);
      setNote({ text: plainErrorMessage(error, undone ? "The change wasn’t made again. Try again." : "The change wasn’t undone. Try again."), kind: "problem" });
      return;
    }
    announce(undone ? "The change is back." : "Change undone.");
    await draftChanged();
  }

  async function addPaper(ref: string) {
    const mark = (there: boolean) => setAdded((current) => new Set(there ? [...current, ref] : [...current].filter((other) => other !== ref)));
    mark(true);
    try {
      await studyApi.addPaperFromGraph(studyId, ref);
      announce("Added to the study’s papers.");
    } catch {
      mark(false);
      setNote({ text: "The paper wasn’t added. Check the connection and try again.", kind: "problem" });
    }
  }

  function showBeside(next: RailId) {
    setRail(next);
    writeRail(studyId, next);
  }

  function openForm(field?: string) {
    /* The form edits the study's name: pick up a rename made elsewhere. */
    onProtocolChanged?.();
    setFormField(field);
    setFormOpen(true);
  }
  function closeForm() {
    setFormOpen(false);
    /* Saving the form leads straight to its next step: reviewing what will be applied. */
    if (reviewAfterSave.current) openReview();
    reviewAfterSave.current = false;
  }
  async function formSaved(compiled: CompileResult) {
    setLive(true);
    setNote(null);
    void draftChanged(compiled);
    reviewAfterSave.current = true;
    await reloadConversation().catch(() => undefined);
  }

  /* A link elsewhere can lead to one field of the form (`editProtocol`). */
  const [params, setParams] = useSearchParams();
  const wanted = params.get("edit");
  const openWanted = useEffectEvent(() => {
    setParams((prev) => { prev.delete("edit"); return prev; }, { replace: true });
    openForm(wanted ?? undefined);
  });
  useEffect(() => {
    if (wanted && live && load === "ready") openWanted();
  }, [wanted, live, load]);

  function openReview() {
    setApplyError(null);
    setReview("open");
  }

  async function applyDraft() {
    if (!draft?.valid || checking || review === "applying") return;
    setReview("applying");
    setApplyError(null);
    try {
      await conversationApi.approve(studyId, draft.compilationId);
      setReview((now) => (now === "closed" ? now : "applied"));
      setNote(null);
      setSinceSummary("applied");
      onProtocolChanged?.();
    } catch (error) {
      setReview((now) => (now === "closed" ? now : "open"));
      setApplyError(plainErrorMessage(error, "The protocol couldn’t be applied. Try again."));
      if (error instanceof ApiError && error.status === 409) {
        // It moved on elsewhere: show what it is now.
        await reloadConversation().catch(() => undefined);
        await refreshDraft();
      }
    }
  }

  /* Where the draft stands. The summary is the authority; what was done here
   * since it was loaded comes first. */
  const recorded = summary?.draftState ?? (summary?.hasProtocol ? "applied" : "none");
  const draftState: DraftState =
    sinceSummary === "applied" ? "applied"
    : sinceSummary === "changed" ? (recorded === "applied" || recorded === "changed" ? "changed" : "draft")
    : recorded;
  const needsFix = Boolean(draft?.errors.length) && draftState !== "none";
  /* A study with a protocol but no conversation opens on that protocol. */
  const showProtocol = welcome && (draftState !== "none" || Boolean(draft?.valid));
  const title = asRecord(draft?.protocol.study).title;
  const protocolTitle = typeof title === "string" && title.trim() && !/^draft$/i.test(title.trim()) && title.trim() !== summary?.name ? title.trim() : undefined;

  // The welcome and active views mount different composers. Recover focus
  // after React commits each transition, including a return to welcome on failure.
  useLayoutEffect(() => {
    if (!restoreComposerFocus.current) return;
    if (!document.activeElement || document.activeElement === document.body) composer.current?.focus({ preventScroll: true });
    if (!streaming) restoreComposerFocus.current = false;
  }, [streaming, welcome]);

  // An empty study the researcher just opened: the message box is the one
  // useful next step, so start there unless something else has focus.
  const welcomeFocused = useRef(false);
  useEffect(() => {
    if (!welcome || welcomeFocused.current || showProtocol) return;
    welcomeFocused.current = true;
    if (!document.activeElement || document.activeElement === document.body) composer.current?.focus({ preventScroll: true });
  }, [welcome, showProtocol]);

  /* Puts an opening into the composer for the researcher to edit; only the human sends. */
  function takeOpening(text: string) {
    setInput((current) => (current.trim() ? `${current.trimEnd()}\n\n${text}` : text));
    queueMicrotask(() => {
      const el = composer.current;
      el?.focus({ preventScroll: true });
      el?.setSelectionRange(el.value.length, el.value.length);
    });
  }

  const messageComposer = load !== "ready" ? null : assistantAvailable ? (
    <form className="w-full max-w-reading" onSubmit={(event) => { event.preventDefault(); send(); }}>
      <div className="composer">
        <textarea
          ref={composer}
          dir="auto"
          className="focus-ring-owned type-body-lg"
          placeholder={showProtocol ? "What should change?" : welcome ? "A research question" : "Message"}
          value={input}
          rows={1}
          onChange={(event) => setInput(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
              event.preventDefault();
              send();
            }
          }}
          aria-label="Message the design assistant"
        />
        {/* One button that turns into Stop and back, so focus never drops. */}
        <Button
          type={streaming ? "button" : "submit"}
          size="icon"
          variant="secondary"
          aria-label={streaming ? "Stop reply" : "Send"}
          title={streaming ? "Stop reply" : "Send message"}
          aria-disabled={!streaming && !input.trim() ? true : undefined}
          onClick={streaming ? (event) => { event.preventDefault(); stopReply(); } : undefined}
        >
          {streaming ? <Square aria-hidden /> : <Send aria-hidden />}
        </Button>
      </div>
    </form>
  ) : (
    <div className="flex w-full flex-wrap items-center justify-between gap-x-4 gap-y-2 border-t border-border pt-3">
      <p className="type-note text-text-muted">No language model is connected.</p>
      <Button asChild size="sm" variant="secondary"><Link to="/settings" state={{ from: studyPath }}>Connect a model</Link></Button>
    </div>
  );

  const notice = note && (
    <Notice
      kind={note.kind}
      action={note.settings && <Button asChild size="sm" variant="plain"><Link to="/settings" state={{ from: studyPath }}>Settings</Link></Button>}
      onRetry={note.retry && (() => void retry(note.retry!))}
      retrying={streaming || checking}
    >
      {note.text}
    </Notice>
  );
  const status = draftState !== "none" && (
    <p className={cn("whitespace-nowrap", !showProtocol && "type-caption", needsFix ? "text-critical" : "text-text-muted")}>{needsFix ? "Can’t be applied yet" : DRAFT_STATUS[draftState]}</p>
  );
  // On a page of its own the protocol has the heading and buttons of every page; beside the chat, smaller ones.
  const size = showProtocol ? "default" : "sm";
  const actions = live && (
    <>
      <Button size={size} variant="secondary" onClick={() => openForm()}>Edit details</Button>
      {/* The next step, filled once it can be taken. */}
      {draftState === "applied"
        ? <Button asChild size={size}><Link to="?tab=plan">Plan recruitment</Link></Button>
        : <Button size={size} variant={draft?.valid && !streaming ? "default" : "secondary"} onClick={openReview}>Review protocol</Button>}
    </>
  );

  return (
    <div className="chat-host short:h-auto">
      <div className="chat-workspace split-rail" data-showing={!talked || chatShown ? "chat" : "beside"}>
        {/* Only where there is no room beside the chat. */}
        {talked && (
          <div className="chat-bar">
            <SegmentedControl
              value={chatShown ? "chat" : rail}
              onChange={(next) => {
                setChatShown(next === "chat");
                if (next !== "chat") showBeside(next);
              }}
              aria-label="Show"
              options={[{ value: "chat", label: "Chat" }, ...BESIDE]}
            />
          </div>
        )}
        <section aria-labelledby="chat-heading" className="chat-main flex h-full min-h-0 min-w-0 flex-col overflow-hidden short:h-auto short:overflow-visible">
          <h2 id="chat-heading" className="sr-only">Study design chat</h2>

          <div className="relative min-h-0 min-w-0 flex-1 short:flex-none">
            <div
              ref={scroll.thread}
              tabIndex={0}
              role="region"
              aria-label="Conversation"
              className="scroll-region relative h-full overflow-y-auto overscroll-y-contain [scrollbar-gutter:stable] [overflow-anchor:none] short:h-[70dvh] short:min-h-48"
              {...scroll.handlers}
            >
              {/* Keep the scroll content at least one viewport tall through the
               * welcome-to-chat transition; collapsing it on the first send
               * changes scrollTop while the new exchange is being anchored. */}
              <div ref={scroll.content} className="flex min-h-full flex-col">
                {loading ? (
                  <Loading className="py-6 sm:py-8">Loading conversation…</Loading>
                ) : (
                  <div className={cn("w-full", !showProtocol && "max-w-reading", welcome && !showProtocol ? "m-auto py-8 sm:py-12" : "py-6 sm:py-8")}>
                    {load !== "ready" ? (
                      <Notice
                        kind="problem"
                        retrying={load === "loading"}
                        onRetry={() => {
                          setLoad("loading");
                          setLoadAttempt((attempt) => attempt + 1);
                        }}
                      >
                        The conversation couldn’t be loaded. Check the connection and try again.
                      </Notice>
                    ) : showProtocol ? (
                      <ProtocolStart
                        rows={rows}
                        title={protocolTitle}
                        status={status}
                        actions={actions}
                        composer={
                          <>
                            {assistantAvailable && <p className="type-note text-text-muted">Ask the assistant to change it</p>}
                            {assistantAvailable && messageComposer}
                            {notice}
                          </>
                        }
                      />
                    ) : welcome ? (
                      <ConversationStart
                        onUse={takeOpening}
                        onEnterDetails={live ? () => openForm() : undefined}
                        composer={messageComposer}
                        notice={notice}
                        assistantAvailable={assistantAvailable}
                        studyPath={studyPath}
                      />
                    ) : (
                      <ol aria-label="Messages" className="flex flex-col gap-4">
                        {turns.map((turn) => (
                          // A message sits nearer its reply than the reply before it.
                          <li key={turn.turnId} ref={turn === lastMessage ? scroll.latestMessage : undefined} className={turn.role === "researcher" ? "mt-6 first:mt-0" : undefined}>
                            <ChatTurn
                              turn={turn}
                              onAnswer={turn === reply && !streaming && live && assistantAvailable ? send : undefined}
                              onUndo={turn.turnId === latestChange && !streaming && live ? undo : undefined}
                            />
                          </li>
                        ))}
                        {streaming && <li><StreamingReply ref={incoming} /></li>}
                      </ol>
                    )}
                  </div>
                )}
              </div>
            </div>
            {scroll.away && (
              <Button type="button" size="icon" variant="ghost" aria-label="Jump to latest" title="Jump to latest" className="absolute bottom-3 right-4 border border-border bg-surface text-text sm:right-8" onClick={scroll.jumpToLatest}>
                <ArrowDown aria-hidden />
              </Button>
            )}
          </div>

          {talked && notice && <div className="w-full max-w-reading pt-2">{notice}</div>}

          {/* The same column as the messages, so the composer lines up with them. */}
          {talked && messageComposer && <div className="w-full max-w-reading pb-6 pt-2">{messageComposer}</div>}
        </section>

        {/* Before the first message the page itself is the question, or the protocol to start from. */}
        {talked && (
          <aside aria-label="Beside the chat" className="chat-rail sheet min-h-0 min-w-0 flex-col overflow-hidden short:max-h-dvh">
            <div className="rail-switch min-h-14 shrink-0 items-center border-b border-border px-5 py-2">
              <SegmentedControl value={rail} onChange={showBeside} className="-ml-2" aria-label="Show beside the chat" options={BESIDE} />
            </div>
            <div className="min-h-0 min-w-0 flex-1 overflow-hidden">
              {rail === "similar" ? (
                <SimilarStudies studies={similar} added={added} onAdd={live ? (ref) => void addPaper(ref) : undefined} onCompare={() => setEvidenceOpen(true)} />
              ) : (
                <PlanPanel rows={rows} threats={draft?.threats ?? []} status={status} actions={actions} />
              )}
            </div>
          </aside>
        )}

        {formOpen && (
          <ManualProtocolDialog
            studyId={studyId}
            /* Undefined until the current draft is known: the form then loads
             * it itself and never opens blank over a saved draft. */
            protocol={checking ? undefined : draft?.protocol}
            baseCompilationId={checking ? null : draft?.compilationId ?? null}
            studyName={summary?.name}
            focusField={formField}
            onClose={closeForm}
            onEntered={formSaved}
            onDraftChanged={() => {
              onProtocolChanged?.();
              void reloadConversation().catch(() => undefined);
            }}
          />
        )}
        <EvidenceDialog
          open={evidenceOpen}
          onOpenChange={setEvidenceOpen}
          studyId={studyId}
          questions={rows.find((row) => row.id === "question")?.values[0]?.texts ?? []}
          onUsed={async () => {
            await reloadConversation();
            setEvidenceOpen(false);
            announce("The design is in the protocol.");
            await draftChanged();
          }}
        />
        <FinishReview
          open={review !== "closed"}
          onOpenChange={(open) => { if (!open) setReview("closed"); }}
          compile={draft}
          compiling={checking}
          applying={review === "applying"}
          applyError={applyError}
          applied={review === "applied"}
          onApply={applyDraft}
          studyId={studyId}
          onEdit={live ? (field) => { setReview("closed"); openForm(field); } : undefined}
        />
      </div>
    </div>
  );
}
