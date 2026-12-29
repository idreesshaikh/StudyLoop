import { useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Checkbox } from "@/components/ui/checkbox";
import { Field } from "@/components/ui/field";
import { Button } from "@/components/ui/button";
import { Notice } from "@/components/ui/notice";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { StableLabel } from "@/components/ui/stable-label";
import { api, type EnrollmentTokenView } from "@/lib/api";
import { announce } from "@/lib/announce";
import type { StudyWorkspace } from "@/lib/workspaceSetting";
import { conditionLabel, GRAIN_OPTIONS, describeMintError, mintCountProblem } from "@/lib/uiText";
import { CopyInvitation } from "./CopyInvitation";
import { copyText, saveFile } from "./clipboard";
import { byParticipant, conditionText, linksCsv, linksTable } from "./roster";
import { folderSentence, StudyFolderField, type StudyFolderHandle } from "./StudyFolderField";
import { LocalAddressNotice } from "./LocalAddressNotice";

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/* Creates one link per participant. Closing the dialog forgets what was chosen
 * for this batch. While links are being created it stays open, so the result is
 * never hidden. */
export function MintDialog({
  studyId,
  sessionsEach,
  groups,
  changed,
  disabled,
  onMinted,
}: {
  studyId: string;
  /** How many sessions one participant takes part in; 0 while unknown. */
  sessionsEach: number;
  /** The existing groups the study compares, one of which these participants belong to; null where StudyLoop gives the condition. */
  groups: string[] | null;
  /** The draft was changed since it was applied, which these links won't know. */
  changed: boolean;
  disabled: boolean;
  onMinted: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [countText, setCountText] = useState("1");
  const [countTouched, setCountTouched] = useState(false);
  const countProblem = mintCountProblem(countText);
  const count = countProblem ? 0 : Number(countText.trim());
  const [group, setGroup] = useState("");
  const [groupMissing, setGroupMissing] = useState(false);
  const [grain, setGrain] = useState<"participant" | "session">("participant");
  const [pilot, setPilot] = useState(false);
  const [workspace, setWorkspace] = useState<StudyWorkspace | null>(null);
  const [minted, setMinted] = useState<EnrollmentTokenView[]>([]);
  const [copied, setCopied] = useState(false);
  const [minting, setMinting] = useState(false);
  const [error, setError] = useState("");
  const countField = useRef<HTMLInputElement>(null);
  const groupField = useRef<HTMLButtonElement>(null);
  const title = useRef<HTMLHeadingElement>(null);
  const folder = useRef<StudyFolderHandle>(null);
  const copiedTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  useEffect(() => () => clearTimeout(copiedTimer.current), []);

  /* Nothing from one batch reaches the next. */
  const reset = () => {
    setCountText("1");
    setCountTouched(false);
    setGroup("");
    setGroupMissing(false);
    setGrain("participant");
    setPilot(false);
    setMinted([]);
    setCopied(false);
    setError("");
    folder.current?.reset();
  };

  const changeOpen = (next: boolean) => {
    if (!next && minting) return;
    if (!next) reset();
    setOpen(next);
  };

  const submit = async () => {
    if (minting) return;
    if (countProblem) {
      setCountTouched(true);
      countField.current?.focus();
      return;
    }
    if (groups && !group) {
      setGroupMissing(true);
      groupField.current?.focus();
      return;
    }
    setMinting(true);
    setError("");
    try {
      // A typed folder is part of the request; stop at its problem.
      if (folder.current && !(await folder.current.commit())) return;
      const rows = await api.mintEnrollmentTokens(studyId, count, grain, pilot, group || undefined);
      const links = [...rows].sort(byParticipant);
      // The answer takes the form's frame, so the dialog doesn't change size under the pointer.
      const frame = title.current?.closest<HTMLElement>('[role="dialog"]');
      if (frame) frame.style.height = `${frame.offsetHeight}px`;
      flushSync(() => setMinted(links));
      onMinted();
      // The title now says how many; reading it is the announcement.
      title.current?.focus();
    } catch (e) {
      setError(describeMintError(e));
    } finally {
      setMinting(false);
    }
  };

  const copyAll = async () => {
    setError("");
    try {
      await copyText(linksTable(minted));
      setCopied(true);
      announce(`${plural(minted.length, "link")} copied`);
      clearTimeout(copiedTimer.current);
      copiedTimer.current = setTimeout(() => setCopied(false), 2000);
    } catch {
      setError("Your browser didn’t allow copying. Download the links instead.");
    }
  };

  const done = minted.length > 0;

  return (
    <Dialog open={open} onOpenChange={changeOpen}>
      <DialogTrigger asChild>
        <Button disabled={disabled}>Create participant links</Button>
      </DialogTrigger>
      <DialogContent initialFocus={countField}>
        <DialogHeader>
          <DialogTitle ref={title} tabIndex={-1} className="outline-none">
            {done ? `${plural(minted.length, "link")} created` : "Create participant links"}
          </DialogTitle>
          <DialogDescription>
            {done
              ? "Send each participant their own invitation. It has the install step and their personal link."
              : `One link per participant${sessionsEach > 1 ? `, for ${sessionsEach === 2 ? "both" : "all"} their sessions` : ""}. Each opens the study in VS Code.`}
          </DialogDescription>
        </DialogHeader>
        <DialogBody>
          {done ? (
            <div className="flex flex-col gap-4">
              <LocalAddressNotice address={minted[0]?.connectionString} />
              {/* Only once the saved folder is known; unknown isn't "none". */}
              {workspace && <p className="type-body text-text-muted [overflow-wrap:anywhere]">{folderSentence(workspace)}</p>}
              <ul aria-label="New links" className="flex flex-col divide-y divide-border">
                {minted.map((link) => (
                  <li key={link.id} className="flex flex-wrap items-center gap-x-4 gap-y-1 py-2.5">
                    <div className="flex min-w-0 flex-1 basis-40 flex-col">
                      <span className="type-body font-medium text-text">{link.participantId}</span>
                      <span dir="auto" className="type-caption text-text-muted">{conditionText(link)}</span>
                    </div>
                    <CopyInvitation link={link} />
                  </li>
                ))}
              </ul>
            </div>
          ) : (
            <form
              id="mint-form"
              className="form-stack"
              noValidate
              onSubmit={(event) => {
                event.preventDefault();
                void submit();
              }}
            >
              {changed && (
                <Notice>
                  Changes to the protocol aren’t applied yet. These links use the protocol as it was last applied.
                </Notice>
              )}
              <Field
                label="How many"
                className="max-w-48"
                hint="A whole number from 1 to 100."
                error={countTouched ? (countProblem ?? undefined) : undefined}
              >
                <Input
                  ref={countField}
                  type="number"
                  min={1}
                  max={100}
                  inputMode="numeric"
                  stepper
                  quantity
                  value={countText}
                  readOnly={minting}
                  onChange={(e) => {
                    setCountText(e.target.value);
                    setError("");
                  }}
                  onBlur={() => setCountTouched(true)}
                />
              </Field>
              {groups && (
                <Field
                  label="Group"
                  className="max-w-48"
                  hint="The one they belong to already."
                  error={groupMissing && !group ? "Choose their group." : undefined}
                  required
                >
                  <Select
                    ref={groupField}
                    value={group || undefined}
                    disabled={minting}
                    onValueChange={(next) => {
                      setGroup(next);
                      setError("");
                    }}
                    options={groups.map((name) => ({ value: name, label: conditionLabel(name) }))}
                  />
                </Field>
              )}
              <Checkbox
                label={count === 1 ? "This is a pilot" : "These are pilots"}
                description="To try the study out. Pilots don’t take a place in the study, and their sessions stay out of the analysis."
                checked={pilot}
                disabled={minting}
                onChange={(e) => setPilot(e.target.checked)}
              />
              {/* Each link is a new participant. Where one person has several
                * sessions, a link per session would store them as several people. */}
              {sessionsEach === 1 && (
                <div className="field">
                  <span className="type-label text-text" aria-hidden>Link type</span>
                  <SegmentedControl aria-label="Link type" value={grain} onChange={setGrain} options={[...GRAIN_OPTIONS]} />
                  <p className="type-note text-text-muted">
                    {grain === "participant"
                      ? "Works again if the participant has to reconnect."
                      : "Works once. Another link is always a new participant."}
                  </p>
                </div>
              )}
              <StudyFolderField ref={folder} studyId={studyId} readOnly={minting} onSaved={setWorkspace} />
            </form>
          )}
        </DialogBody>
        <DialogFooter error={error}>
          {done ? (
            <>
              <Button
                variant="secondary"
                onClick={() => {
                  saveFile(`${studyId}-participant-links.csv`, linksCsv(minted));
                  announce(`${plural(minted.length, "link")} downloaded`);
                }}
              >
                Download CSV
              </Button>
              <Button
                variant="secondary"
                aria-label={`Copy all ${plural(minted.length, "link")}`}
                onClick={() => void copyAll()}
              >
                <StableLabel widest="Copy all">{copied ? "Copied" : "Copy all"}</StableLabel>
              </Button>
              {/* Its own key: reused as the form's submit button, the element would submit the form on this same click. */}
              <Button key="done" onClick={() => changeOpen(false)}>Done</Button>
            </>
          ) : (
            <>
              <Button type="button" variant="secondary" aria-disabled={minting || undefined} onClick={() => changeOpen(false)}>
                Cancel
              </Button>
              <Button type="submit" form="mint-form" busy={minting}>Create</Button>
            </>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
