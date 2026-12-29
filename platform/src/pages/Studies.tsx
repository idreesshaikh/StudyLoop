import { useEffect, useMemo, useRef, useState } from "react";
import { PageHeader } from "@/components/shell/PageHeader";
import { Link, useNavigate } from "react-router-dom";
import { Ellipsis } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { Loading, Notice } from "@/components/ui/notice";
import { paginate, Pagination } from "@/components/ui/pagination";
import { SearchField } from "@/components/ui/search-field";
import { RenameStudy } from "@/components/shell/RenameStudy";
import { EmptyState } from "@/components/shell/EmptyState";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogBody,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { api, type StudySummary } from "@/lib/api";
import { DEMO } from "@/lib/guide";
import { clearSavedForm } from "@/lib/manualProtocol";
import { useAsync } from "@/lib/useAsync";
import { clampName, NAME_MAX_LENGTH, plainErrorMessage } from "@/lib/uiText";
import { browserNameStore, rememberStudyName, studyDisplayName } from "@/lib/studyNames";
import { announce } from "@/lib/announce";
import { whenLabel } from "@/lib/dates";
import { isRunning } from "@/lib/sessionReview";
import { studyApi } from "@/lib/studyApi";
import { studySessions } from "@/lib/studySessions";

/** What is still open in a study's protocol. An ordinary state needs no words. */
const OPEN_WORK: Partial<Record<NonNullable<StudySummary["draftState"]>, string>> = { draft: "draft not applied", changed: "changes not applied" };

/** How far a study is: "25 of 48 sessions". */
function Progress({ studyId }: { studyId: string }) {
  const { data: status } = useAsync(() => studyApi.status(studyId), [studyId]);
  if (!status) return null;
  const { recorded, total } = studySessions({
    sessions: status.sessions,
    plannedParticipants: status.plannedParticipants,
    sessionsEach: status.plannedSessionsPerParticipant,
    isRunning: (session) => isRunning(session, status),
  });
  const planned = Math.max(total, status.plannedParticipants * status.plannedSessionsPerParticipant);
  return planned > 0 && <span className="whitespace-nowrap type-caption tabular text-text-muted">{recorded} of {planned} sessions</span>;
}

export function Studies() {
  const navigate = useNavigate();
  const { data, loading, error, reload, setData } = useAsync(() => api.listStudies(), []);
  const [composing, setComposing] = useState(false);
  const [name, setName] = useState("");
  /** Another study's exported file to start from. */
  const [file, setFile] = useState<File | null>(null);
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState("");
  const [copyError, setCopyError] = useState("");
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState("");
  const [deleteTarget, setDeleteTarget] = useState<StudySummary | null>(null);
  const [renameTarget, setRenameTarget] = useState<{ id: string; name: string } | null>(null);
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(0);
  const nameRef = useRef<HTMLInputElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const chooseRef = useRef<HTMLButtonElement>(null);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const keepRef = useRef<HTMLButtonElement>(null);
  const names = browserNameStore();

  const studies = useMemo(
    () =>
      (data ?? [])
        .map((study) => ({ study, title: studyDisplayName(names, study.id, study.name) }))
        .sort(
          (a, b) =>
            (b.study.updatedAt ?? "").localeCompare(a.study.updatedAt ?? "") || a.title.localeCompare(b.title),
        ),
    [data, names],
  );
  const query = search.trim().toLocaleLowerCase();
  const results = paginate(
    query ? studies.filter(({ title }) => title.toLocaleLowerCase().includes(query)) : studies,
    page,
  );

  const startCreating = () => {
    setCreateError("");
    setComposing(true);
  };

  const changeComposing = (open: boolean) => {
    if (creating || open) return;
    setComposing(false);
    setName("");
    setFile(null);
    setCreateError("");
  };

  const create = async () => {
    const title = name.trim();
    if ((!title && !file) || creating) return;
    setCreating(true);
    setCreateError("");
    try {
      const study = file
        ? await api.createStudyFromFile(title, await file.text())
        : await api.createStudy(title);
      if (title) rememberStudyName(names, study.id, title);
      navigate(`/studies/${encodeURIComponent(study.id)}`);
    } catch (e) {
      setCreateError(plainErrorMessage(e, "The study couldn’t be created. Try again."));
    } finally {
      setCreating(false);
    }
  };

  const duplicate = async (study: StudySummary, title: string) => {
    setCopyError("");
    const name = `${clampName(title, NAME_MAX_LENGTH - 5)} copy`;
    try {
      const { id } = await api.duplicateStudy(study.id, name);
      rememberStudyName(names, id, name);
      navigate(`/studies/${encodeURIComponent(id)}`);
    } catch (e) {
      setCopyError(plainErrorMessage(e, `“${title}” couldn’t be duplicated. Try again.`));
    }
  };

  const remove = async () => {
    if (!deleteTarget || deleting) return;
    setDeleting(true);
    setDeleteError("");
    try {
      await api.deleteStudy(deleteTarget.id);
      clearSavedForm(deleteTarget.id);
      setData((current) => current?.filter((study) => study.id !== deleteTarget.id) ?? null);
      setDeleteTarget(null);
      announce(`${deleteName} deleted`);
      reload();
    } catch (e) {
      setDeleteError(plainErrorMessage(e, "The study couldn’t be deleted. Try again."));
    } finally {
      setDeleting(false);
    }
  };

  const changeDeleteOpen = (open: boolean) => {
    if (deleting) return;
    if (!open) {
      setDeleteTarget(null);
      setDeleteError("");
    }
  };

  const deleteName = deleteTarget
    ? studyDisplayName(names, deleteTarget.id, deleteTarget.name)
    : "";

  /* Say how a search went once typing pauses, not at every letter. */
  useEffect(() => {
    if (!query) return;
    const timer = setTimeout(() => {
      announce(results.total === 0 ? "No matching studies" : `${results.total} matching ${results.total === 1 ? "study" : "studies"}`);
    }, 600);
    return () => clearTimeout(timer);
  }, [query, results.total]);

  const searchable = studies.length > 25 || Boolean(search);

  return (
    <div className="mx-auto flex max-w-work flex-col gap-section p-gutter">
      <PageHeader
        level={1}
        headingRef={headingRef}
        title="Studies"
        /* Hidden only when the empty state offers its own. */
        actions={!(data && data.length === 0) && <Button onClick={startCreating}>New study</Button>}
      />

      {error && (
        <Notice kind="problem" onRetry={reload}>
          Your studies couldn’t be loaded. {error}
        </Notice>
      )}

      {copyError && <Notice kind="problem">{copyError}</Notice>}

      {loading && !data && (
        <Loading>Loading studies…</Loading>
      )}

      {data && data.length === 0 && (
        <EmptyState
          title="No studies yet"
          line="Start with your own question, or adapt a template."
          className="py-24"
          action={
            <div className="flex flex-wrap justify-center gap-2">
              <Button onClick={startCreating}>
                New study
              </Button>
              <Button asChild variant="secondary">
                <Link to="/repertoire">Browse templates</Link>
              </Button>
              {/* StudyLoop's own app opens its example instead (desktop/main.cjs). */}
              <Button asChild variant="ghost" className="w-full">
                <a href={DEMO} target="_blank" rel="noreferrer">Look at an example first</a>
              </Button>
            </div>
          }
        />
      )}

      {studies.length > 0 && (
        <div className="flex min-w-0 flex-col gap-3">
          {searchable && (
            <SearchField
              label="Search studies"
              value={search}
              onChange={(value) => {
                setSearch(value);
                setPage(0);
              }}
            />
          )}
          {results.rows.length === 0 ? (
            <p className="py-10 text-center type-body text-text-muted">No matching studies.</p>
          ) : (
            <ul aria-label="Study results" className="-mx-4 flex flex-col">
              {results.rows.map(({ study, title }) => (
                <li key={study.id} className="group relative flex items-center rounded-plate hover:bg-surface">
                  <Link
                    to={`/studies/${encodeURIComponent(study.id)}`}
                    className="focus-ring-owned flex min-h-20 min-w-0 flex-1 flex-wrap items-center justify-between gap-x-8 gap-y-2 rounded-plate px-4 py-4 focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-[color:var(--focus-ring)] focus-visible:-outline-offset-2"
                  >
                    <span className="flex min-w-0 flex-1 basis-60 flex-col gap-1">
                      <span dir="auto" className="min-w-0 type-subhead text-text [overflow-wrap:anywhere]">{title}</span>
                      <span className="type-caption text-text-muted">
                        {[study.updatedAt && `Edited ${whenLabel(study.updatedAt)}`, study.draftState && OPEN_WORK[study.draftState]].filter(Boolean).join(", ")}
                      </span>
                    </span>
                    {study.hasProtocol && <Progress studyId={study.id} />}
                  </Link>
                  <DropdownMenu>
                    <DropdownMenuTrigger asChild>
                      <Button
                        type="button"
                        variant="ghost"
                        size="icon"
                        aria-label={`More for ${title}`}
                        title="More"
                        className="mr-2"
                      >
                        <Ellipsis aria-hidden />
                      </Button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end">
                      <DropdownMenuItem onSelect={() => setRenameTarget({ id: study.id, name: title })}>
                        Rename study
                      </DropdownMenuItem>
                      {study.hasProtocol && (
                        <DropdownMenuItem onSelect={() => void duplicate(study, title)}>
                          Duplicate study
                        </DropdownMenuItem>
                      )}
                      <DropdownMenuItem
                        destructive
                        onSelect={() => {
                          setDeleteError("");
                          setDeleteTarget(study);
                        }}
                      >
                        Delete study
                      </DropdownMenuItem>
                    </DropdownMenuContent>
                  </DropdownMenu>
                </li>
              ))}
            </ul>
          )}
          <Pagination {...results} label="Studies" onChange={setPage} />
        </div>
      )}

      <Dialog open={composing} onOpenChange={changeComposing}>
        <DialogContent initialFocus={nameRef}>
          <DialogHeader>
            <DialogTitle>New study</DialogTitle>
          </DialogHeader>
          <DialogBody>
            <form
              id="new-study"
              className="form-stack"
              onSubmit={(event) => {
                event.preventDefault();
                void create();
              }}
            >
              <Field label="Study name" required={!file}>
                <Input
                  ref={nameRef}
                  dir="auto"
                  autoComplete="off"
                  placeholder={file ? "The name in the file" : "Old and new design compared"}
                  value={name}
                  onChange={(event) => setName(event.target.value)}
                  maxLength={NAME_MAX_LENGTH}
                  readOnly={creating}
                />
              </Field>
              <div className="flex items-center gap-3">
                <input
                  ref={fileRef}
                  type="file"
                  accept=".yaml,.yml,application/yaml"
                  className="sr-only"
                  tabIndex={-1}
                  aria-hidden
                  onChange={(event) => {
                    const chosen = event.target.files?.[0];
                    event.target.value = "";
                    if (chosen) {
                      setFile(chosen);
                      setCreateError("");
                      announce(`${chosen.name} chosen`);
                    }
                    chooseRef.current?.focus();
                  }}
                />
                <Button
                  ref={chooseRef}
                  type="button"
                  size="sm"
                  variant="secondary"
                  aria-disabled={creating || undefined}
                  onClick={() => !creating && fileRef.current?.click()}
                >
                  Start from a study file…
                </Button>
                {file && (
                  <>
                    <p dir="auto" title={file.name} className="min-w-0 flex-1 truncate type-note text-text-muted">{file.name}</p>
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      className="-mr-3"
                      aria-label="Remove the study file"
                      aria-disabled={creating || undefined}
                      onClick={() => {
                        if (creating) return;
                        setFile(null);
                        chooseRef.current?.focus();
                      }}
                    >
                      Remove
                    </Button>
                  </>
                )}
              </div>
            </form>
          </DialogBody>
          <DialogFooter error={createError}>
            <Button type="button" variant="secondary" disabled={creating} onClick={() => changeComposing(false)}>
              Cancel
            </Button>
            <Button type="submit" form="new-study" disabled={!name.trim() && !file} busy={creating}>
              Create study
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <RenameStudy study={renameTarget} onClose={() => setRenameTarget(null)} onRenamed={reload} />

      <Dialog
        open={Boolean(deleteTarget)}
        onOpenChange={changeDeleteOpen}
      >
        {/* The deleted row's menu is gone: carry on from the page's name. */}
        <DialogContent initialFocus={keepRef} fallbackFocus={() => headingRef.current}>
          <DialogHeader>
            <DialogTitle>Delete this study?</DialogTitle>
          </DialogHeader>
          <DialogBody>
            <DialogDescription>
              “<bdi>{deleteName}</bdi>”{deleteTarget?.updatedAt ? `, edited ${whenLabel(deleteTarget.updatedAt)},` : ""} and its
              collected data will be permanently deleted. This can’t be undone.
            </DialogDescription>
          </DialogBody>
          <DialogFooter error={deleteError}>
            <Button ref={keepRef} variant="secondary" disabled={deleting} onClick={() => changeDeleteOpen(false)}>
              Cancel
            </Button>
            <Button variant="danger" busy={deleting} onClick={() => void remove()}>
              Delete study
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
