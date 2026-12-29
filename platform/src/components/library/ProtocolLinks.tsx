import { useRef, useState } from "react";
import { Checkbox } from "@/components/ui/checkbox";
import { ActionError, Notice } from "@/components/ui/notice";
import { studyApi, type Paper } from "@/lib/studyApi";
import { plainErrorMessage } from "@/lib/uiText";
import { linkLabel, unknownLinks, type LinkGroup } from "@/lib/protocolTargets";

/* Which research questions, conditions and measures a paper supports, chosen
 * by their text and saved at every tick. Links to what the protocol no longer
 * names stay listed, and stay saved until unticked. */
export function ProtocolLinks({
  studyId,
  paper,
  groups,
  protocol,
  onSaved,
  onRetryProtocol,
}: {
  studyId: string;
  paper: Paper;
  groups: LinkGroup[];
  protocol: "loading" | "ready" | "none" | "error";
  onSaved: (links: string[]) => void;
  onRetryProtocol: () => void;
}) {
  const [chosen, setChosen] = useState(paper.links);
  const [error, setError] = useState<string | null>(null);
  const saved = useRef(paper.links);
  /* One save at a time, each with every tick so far, so the last one holds. */
  const saving = useRef<Promise<unknown>>(Promise.resolve());
  const [first] = useState(paper.links);
  const unknown = unknownLinks(first, groups);

  /* Nothing to link to and nothing linked: say nothing. */
  if (protocol === "loading" || (protocol !== "ready" && paper.links.length === 0)) return null;

  const toggle = (value: string, on: boolean) => {
    const next = on ? [...chosen, value] : chosen.filter((link) => link !== value);
    setChosen(next);
    setError(null);
    const save = saving.current.then(async () => {
      try {
        saved.current = (await studyApi.setPaperLinks(studyId, paper.paperRef, next)).links;
        onSaved(saved.current);
      } catch (e) {
        if (saving.current !== save) return; // A later tick carries this one too.
        setChosen(saved.current);
        setError(plainErrorMessage(e, "The link couldn’t be saved. Try again."));
      }
    });
    saving.current = save;
  };

  const shown = [...groups, { key: "unknown", title: "No longer in the protocol", targets: unknown.map((value) => ({ value, label: value })) }];
  return (
    <section className="flex flex-col gap-3" aria-label="Protocol links">
      <div className="flex min-h-[1lh] flex-wrap items-baseline gap-x-4">
        <h4 className="type-label text-text">Protocol links</h4>
        <ActionError>{error}</ActionError>
      </div>
      {protocol === "ready" ? shown.filter(({ targets }) => targets.length).map((group) => (
        <fieldset key={group.key} className="form-section gap-0.5">
          <legend className="mb-1 type-caption text-text-muted">{group.title}</legend>
          {group.targets.map((target) => (
            <Checkbox
              key={target.value}
              label={<span dir="auto">{target.label}</span>}
              checked={chosen.includes(target.value)}
              onChange={(event) => toggle(target.value, event.target.checked)}
            />
          ))}
        </fieldset>
      )) : (
        <>
          <ul className="flex flex-col gap-2 type-body text-text">
            {paper.links.map((link) => <li key={link}><bdi>{linkLabel(link, groups)}</bdi></li>)}
          </ul>
          {protocol === "error" && (
            <Notice kind="problem" onRetry={onRetryProtocol}>
              The protocol couldn’t be loaded, so links can’t be changed right now.
            </Notice>
          )}
        </>
      )}
    </section>
  );
}
