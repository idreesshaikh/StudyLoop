import { useEffect, useRef, useState, type ReactNode } from "react";
import { Ellipsis } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogBody, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { announce } from "@/lib/announce";
import { vscodeDeepLink } from "@/lib/extension";
import { api, type EnrollmentTokenView, type ToggleCatalogEntry } from "@/lib/api";
import { plainErrorMessage } from "@/lib/uiText";
import { CaptureFactsList } from "./CaptureSettings";
import { CopyInvitation } from "./CopyInvitation";
import { linkFacts } from "./captureSummary";
import { copyText } from "./clipboard";
import { conditionOrder, conditionText, shareable } from "./roster";

/** What can be done with one participant's link, and the questions that come before what can't be undone. */
export function LinkMenu({
  studyId,
  link,
  linked,
  expected,
  recorded,
  canMint,
  catalog,
  onChanged,
}: {
  studyId: string;
  link: EnrollmentTokenView;
  /** Whether participants join this study with their link. */
  linked: boolean;
  /** Whether a session of this participant is still to come. */
  expected: boolean;
  /** Whether a session of this participant is recorded. */
  recorded: boolean;
  canMint: boolean;
  catalog: ToggleCatalogEntry[];
  onChanged: () => void;
}) {
  const [asking, setAsking] = useState<"revoke" | "dropout" | "replace" | "capture" | "delete" | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [replacement, setReplacement] = useState<EnrollmentTokenView | null>(null);
  const keep = useRef<HTMLButtonElement>(null);
  const done = useRef<HTMLButtonElement>(null);
  // The button that had focus is gone once the replacement exists.
  useEffect(() => {
    if (replacement) done.current?.focus();
  }, [replacement]);

  const name = link.participantId;
  const connected = link.status === "paired" || link.status === "streaming";
  const revocable = canMint && linked && (connected || link.status === "unredeemed");
  /* Only where each participant has a place in a balanced order; a condition drawn at random has none to pass on. */
  const replaceable = canMint && linked && link.status !== "revoked" && conditionOrder(link).length > 1;
  /* Whom StudyGaze recorded has no link to open: revoking it only says that nobody waits for this participant any more. */
  const opens = linked || connected;
  const droppable = canMint && !linked && expected;
  const deletable = canMint && recorded;

  const ask = (what: typeof asking) => {
    setError("");
    setReplacement(null);
    setAsking(what);
  };
  const close = () => !busy && setAsking(null);
  const act = async (work: () => Promise<void>, failed: string) => {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await work();
      onChanged();
    } catch (e) {
      setError(plainErrorMessage(e, failed));
    } finally {
      setBusy(false);
    }
  };
  const revoke = (said: string, failed: string) =>
    act(async () => {
      await api.revokeEnrollmentToken(studyId, link.id);
      setAsking(null);
      announce(said);
    }, failed);
  const replace = () =>
    act(async () => {
      const next = await api.replaceParticipant(studyId, link);
      setReplacement(next);
      announce(`${next.participantId} replaces ${name}`);
    }, "The participant couldn’t be replaced. Try again.");
  const deleteData = () =>
    act(async () => {
      await api.deleteParticipantData(studyId, name);
      setAsking(null);
      announce(`${name}’s data deleted`);
    }, "The data couldn’t be deleted. Try again.");
  const copyLink = () =>
    copyText(link.connectionString ?? "").then(
      () => announce(`Link for ${name} copied`),
      () => announce("Your browser didn’t allow copying. Download the links instead."),
    );

  const order = <bdi>{conditionText(replacement ?? link)}</bdi>;
  // Once replaced, a participant may have no menu left to go back to.
  const question = (title: ReactNode, text: ReactNode, footer: ReactNode) => (
    <DialogContent initialFocus={keep} fallbackFocus={() => document.getElementById("open-session")}>
      <DialogHeader><DialogTitle>{title}</DialogTitle></DialogHeader>
      <DialogBody>
        <DialogDescription>{text}</DialogDescription>
      </DialogBody>
      <DialogFooter error={error}>{footer}</DialogFooter>
    </DialogContent>
  );
  const cancel = <Button ref={keep} variant="secondary" aria-disabled={busy || undefined} onClick={close}>Cancel</Button>;

  return (
    <>
      {(opens || replaceable || droppable || deletable) && (
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button variant="ghost" size="icon" aria-label={`More for ${name}`} title="More"><Ellipsis aria-hidden /></Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            {opens && (
              <>
                {shareable(link) && (
                  <>
                    <DropdownMenuItem onSelect={() => void copyLink()}>Copy link only</DropdownMenuItem>
                    <DropdownMenuItem asChild>
                      <a href={vscodeDeepLink(link.connectionString ?? "")}>Open in VS Code on this computer</a>
                    </DropdownMenuItem>
                  </>
                )}
                <DropdownMenuItem onSelect={() => ask("capture")}>What this link captures</DropdownMenuItem>
                {(replaceable || revocable || deletable) && <DropdownMenuSeparator />}
              </>
            )}
            {replaceable && <DropdownMenuItem onSelect={() => ask("replace")}>Replace participant…</DropdownMenuItem>}
            {droppable && <DropdownMenuItem onSelect={() => ask("dropout")}>Mark as dropped out…</DropdownMenuItem>}
            {revocable && <DropdownMenuItem destructive onSelect={() => ask("revoke")}>Revoke link…</DropdownMenuItem>}
            {deletable && <DropdownMenuItem destructive onSelect={() => ask("delete")}>Delete all data…</DropdownMenuItem>}
          </DropdownMenuContent>
        </DropdownMenu>
      )}

      <Dialog open={asking === "revoke"} onOpenChange={(open) => !open && close()}>
        {question(
          `Revoke ${name}’s link?`,
          <>{name} ({order}) can no longer connect or send data with this link. This can’t be undone.</>,
          <>{cancel}<Button variant="danger" busy={busy} onClick={() => void revoke(`${name}’s link revoked`, "The link couldn’t be revoked. Try again.")}>Revoke link</Button></>,
        )}
      </Dialog>

      <Dialog open={asking === "dropout"} onOpenChange={(open) => !open && close()}>
        {question(
          `Mark ${name} as dropped out?`,
          <>Their other sessions are no longer expected. Data already recorded stays in the study. This can’t be undone.</>,
          <>{cancel}<Button busy={busy} onClick={() => void revoke(`${name} marked as dropped out`, "That couldn’t be saved. Try again.")}>Mark as dropped out</Button></>,
        )}
      </Dialog>

      <Dialog open={asking === "delete"} onOpenChange={(open) => !open && close()}>
        {question(
          `Delete all of ${name}’s data?`,
          <>
            Every session and answer of theirs is deleted from this study, and what you wrote about them. StudyLoop only
            keeps that {name} took part.{" "}
            {linked ? "StudyCode’s files on their computer and" : "Their recordings in StudyGaze and"} exports you
            downloaded aren’t touched. This can’t be undone.
          </>,
          <>{cancel}<Button variant="danger" busy={busy} onClick={() => void deleteData()}>Delete data</Button></>,
        )}
      </Dialog>

      <Dialog open={asking === "replace"} onOpenChange={(open) => !open && close()}>
        {replacement
          ? question(
              `${replacement.participantId} replaces ${name}`,
              <>{order}, with the same tasks.</>,
              <>
                {shareable(replacement) && <CopyInvitation link={replacement} />}
                <Button ref={done} onClick={close}>Done</Button>
              </>,
            )
          : question(
              `Replace ${name}?`,
              <>
                A new participant gets the same conditions and tasks in the same order: {order}.{" "}
                {name}’s link stops working. Data already recorded stays in the study. This can’t be undone.
              </>,
              <>{cancel}<Button busy={busy} onClick={() => void replace()}>Replace participant</Button></>,
            )}
      </Dialog>

      <Dialog open={asking === "capture"} onOpenChange={(open) => !open && close()}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>What {name}’s link captures</DialogTitle>
            <DialogDescription>
              Set when the link was created.{canMint && " To change it, revoke the link and create a new one."}
            </DialogDescription>
          </DialogHeader>
          <DialogBody>
            {catalog.length > 0 && linkFacts(catalog, link)
              ? <CaptureFactsList facts={linkFacts(catalog, link)!} />
              : <p className="type-body text-text-muted">What this link captures isn’t available right now. Try again later.</p>}
          </DialogBody>
          <DialogFooter><Button onClick={close}>Done</Button></DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
