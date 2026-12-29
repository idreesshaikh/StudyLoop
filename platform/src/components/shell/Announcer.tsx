import { useSyncExternalStore } from "react";
import { announcement, subscribeAnnouncements } from "@/lib/announce";

export function Announcer() {
  const text = useSyncExternalStore(subscribeAnnouncements, announcement, announcement);
  return (
    <p role="status" className="sr-only" data-testid="announcer">
      {text}
    </p>
  );
}
