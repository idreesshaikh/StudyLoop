/* One polite voice for results that are only visible: "5 links created",
 * "Link for P02 copied". `Announcer` (AppFrame) renders the message in an
 * always-mounted status region, which stays readable behind an open dialog. */
const listeners = new Set<() => void>();
let message = "";
let timer: ReturnType<typeof setTimeout> | undefined;
let waiting: ReturnType<typeof setTimeout> | undefined;

const CLEAR_AFTER = 6000;

function set(next: string) {
  message = next;
  listeners.forEach((notify) => notify());
}

/** Say one short sentence. Saying the same thing twice is read twice. */
export function announce(text: string) {
  clearTimeout(waiting);
  clearTimeout(timer);
  set("");
  timer = setTimeout(() => {
    set(text);
    timer = setTimeout(() => set(""), CLEAR_AFTER);
  }, 60);
}

/** Say that something still runs after a second, unless its result was said by
 * then. Returns what stops the wait. */
export function announceWait(): () => void {
  clearTimeout(waiting);
  const own = (waiting = setTimeout(() => announce("Working…"), 1000));
  return () => clearTimeout(own);
}

export const announcement = () => message;

export function subscribeAnnouncements(notify: () => void): () => void {
  listeners.add(notify);
  return () => {
    listeners.delete(notify);
  };
}
