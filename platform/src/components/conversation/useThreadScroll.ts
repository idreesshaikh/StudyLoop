import { useCallback, useLayoutEffect, useRef, useState, type KeyboardEvent, type UIEvent } from "react";

const SCROLL_KEYS = [" ", "ArrowDown", "ArrowUp", "End", "Home", "PageDown", "PageUp"];

/** Keeps the newest exchange in view while a reply grows, and lets go as soon as the
 * researcher scrolls to read something else. `follows` is false before the first message:
 * the opening view stays at its top. `changes` are what makes the thread grow. */
export function useThreadScroll(follows: boolean, changes: readonly unknown[]) {
  const thread = useRef<HTMLDivElement>(null);
  const content = useRef<HTMLDivElement>(null);
  const latestMessage = useRef<HTMLLIElement>(null);
  /* "exchange": the last message sits at the top with its reply below it. */
  const mode = useRef<"bottom" | "exchange" | "reading">("bottom");
  const followsEnd = useRef(follows);
  followsEnd.current = follows;
  const automaticTop = useRef<number | null>(null);
  const lastIntent = useRef(0);
  const holdUntil = useRef(0);
  const [away, setAway] = useState(false);

  const follow = useCallback(() => {
    const viewport = thread.current;
    if (!viewport?.clientHeight || mode.current === "reading") return;
    if (!followsEnd.current) {
      setAway(false);
      return;
    }
    const message = latestMessage.current;
    let target = viewport.scrollHeight;
    if (mode.current === "exchange" && message) {
      const bounds = message.getBoundingClientRect();
      const top = viewport.scrollTop + bounds.top - viewport.getBoundingClientRect().top;
      // Leave the question above the reply. For a very long question, keep
      // its last lines so it doesn't occupy the whole viewport.
      target = top + Math.max(0, bounds.height - viewport.clientHeight / 3);
    }
    viewport.scrollTop = target;
    automaticTop.current = viewport.scrollTop;
    setAway(viewport.scrollHeight - viewport.scrollTop - viewport.clientHeight > 24);
  }, []);

  useLayoutEffect(() => {
    if (!thread.current || !content.current) return;
    const observer = new ResizeObserver(follow);
    observer.observe(thread.current);
    observer.observe(content.current);
    return () => observer.disconnect();
  }, [follow]);
  useLayoutEffect(follow, [follow, ...changes]);

  function noteIntent() {
    lastIntent.current = performance.now();
    holdUntil.current = 0;
  }

  return {
    thread,
    content,
    latestMessage,
    /** Something newer is below what is on screen. */
    away: away && follows,
    /** A message was just sent: show it with its reply. */
    showExchange() {
      mode.current = "exchange";
      // A wheel or key press from before must not read as a choice to stay up.
      lastIntent.current = 0;
      setAway(false);
    },
    jumpToLatest() {
      mode.current = "bottom";
      /* A keyboard or wheel scroll animation still running when this is clicked
       * keeps applying its deltas afterwards (Chrome does not cancel it on a
       * programmatic scroll), which left the thread a few pixels short. Hold the
       * bottom through that tail unless the researcher scrolls again. */
      holdUntil.current = performance.now() + 500;
      follow();
      thread.current?.focus({ preventScroll: true });
    },
    handlers: {
      onWheel: noteIntent,
      onTouchMove: noteIntent,
      onPointerDown: noteIntent,
      onKeyDown(event: KeyboardEvent) {
        if (event.target === event.currentTarget && SCROLL_KEYS.includes(event.key)) noteIntent();
      },
      onScroll(event: UIEvent<HTMLElement>) {
        const viewport = event.currentTarget;
        if (!viewport.clientHeight) return;
        const distance = viewport.scrollHeight - viewport.scrollTop - viewport.clientHeight;
        if (distance > 2 && performance.now() < holdUntil.current) {
          follow();
          return;
        }
        // A taller viewport can clamp scrollTop before ResizeObserver runs. Keep
        // the new exchange anchored through that resize.
        const clamped = automaticTop.current !== null && viewport.scrollTop < automaticTop.current && distance <= 2;
        if (!clamped && viewport.scrollTop !== automaticTop.current) {
          // Only an input gesture just before makes it the researcher's choice.
          if (performance.now() - lastIntent.current < 250) mode.current = distance <= 24 ? "bottom" : "reading";
          automaticTop.current = null;
        }
        setAway(distance > 24);
      },
    },
  };
}
