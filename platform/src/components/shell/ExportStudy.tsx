import { useState } from "react";
import { Check, Download } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogBody, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { announce } from "@/lib/announce";
import { studyApi } from "@/lib/studyApi";
import { plainErrorMessage } from "@/lib/uiText";

/* Every export of a study, in the order researchers reach for them. The ones
 * made from the protocol say so until there is one, instead of failing. */
type Export = {
  name: string;
  description: string;
  needsProtocol?: boolean;
  path: string;
};
const EXPORTS: Export[] = [
  {
    name: "Data (.zip)",
    description: "Every session, with a dictionary and a notebook",
    path: "data-bundle",
  },
  {
    name: "Study file (.yaml)",
    description: "Your design, for StudyGaze or a repeat",
    needsProtocol: true,
    path: "study-file",
  },
  {
    name: "Preregistration draft (.md)",
    description: "OSF questions answered from the protocol",
    needsProtocol: true,
    path: "preregistration",
  },
  {
    name: "Replication kit (.tar.gz)",
    description: "Protocol, data, report, pinned versions",
    needsProtocol: true,
    path: "replication-kit",
  },
  {
    name: "Design history (.json)",
    description: "Conversation, decisions and sources",
    path: "conversation/export",
  },
];

export function ExportStudy({ studyId, hasProtocol }: { studyId: string; hasProtocol: boolean }) {
  const [failed, setFailed] = useState<{ item: Export; message: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);

  async function run(item: Export) {
    if (busy) return;
    const { name, path } = item;
    setBusy(true);
    setFailed(null);
    announce(`Preparing ${name}`);
    try {
      await studyApi.download(studyId, path);
      announce(`${name} downloaded`);
      setDone(true);
      setTimeout(() => setDone(false), 2000);
    } catch (error) {
      setFailed({ item, message: plainErrorMessage(error, "Try again in a moment.") });
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button variant="ghost" size="sm" aria-label="Export study" title="Export study" busy={busy} className="[&_svg]:size-4.5">
            <span className="inline-flex" aria-hidden>
              {done ? <Check className="text-positive" /> : <Download />}
            </span>
            <span className="hidden sm:inline">Export</span>
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-80">
          {EXPORTS.map((item) => {
            const unavailable = Boolean(item.needsProtocol) && !hasProtocol;
            return (
              <DropdownMenuItem key={item.name} disabled={unavailable} onSelect={() => void run(item)}>
                <span className="flex flex-col gap-0.5 py-0.5">
                  <span>{item.name}</span>
                  <span className="type-caption font-normal text-text-muted">
                    {unavailable ? "Available after you apply a protocol" : item.description}
                  </span>
                </span>
              </DropdownMenuItem>
            );
          })}
        </DropdownMenuContent>
      </DropdownMenu>
      <Dialog open={Boolean(failed)} onOpenChange={(open) => !open && setFailed(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{failed?.item.name} couldn’t be exported</DialogTitle>
          </DialogHeader>
          <DialogBody>
            <DialogDescription>{failed?.message}</DialogDescription>
          </DialogBody>
          <DialogFooter>
            <Button variant="secondary" onClick={() => setFailed(null)}>Cancel</Button>
            <Button onClick={() => failed && void run(failed.item)}>Try again</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
