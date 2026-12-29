import { Notice } from "@/components/ui/notice";
import { onlyOnThisComputer } from "@/lib/extension";

/* A link carries the server's address. When that address is this computer's
 * own, a participant anywhere else can't connect, and nothing would say why. */
export function LocalAddressNotice({ address, className }: { address?: string | null; className?: string }) {
  if (!address || !onlyOnThisComputer(address)) return null;
  const host = new URL(address).hostname;
  return (
    <Notice className={className}>
      These links only work on this computer ({host}). To invite others, run StudyLoop at an address they can reach.
    </Notice>
  );
}
