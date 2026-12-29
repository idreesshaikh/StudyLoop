/// <reference types="chrome" />
// The page's half of the replay, put into the recorded tab by background.ts: rrweb's recorder, whose events go to the
// service worker in batches that stay here until it says it has them. What is typed is always masked.
import { record } from "rrweb";

// A batch goes out at 50 events, at this size or after 300 ms, whichever comes first.
const BATCH_CHARS = 512 * 1024;
// StudyGaze reads messages up to 24 MB of UTF-8, and an event is sent whole (MESSAGE_MAX_BYTES in background.ts).
const EVENT_MAX_BYTES = 24 * 1024 * 1024;

type Event = { type: number; timestamp: number; data: unknown };
interface Batch { seq: number; events: Event[] }

(() => {
  const w = window as any;
  if (w.__bbRec) return; // put in a second time

  let stopRecord: (() => void) | undefined;
  let recordingId = "";
  let documentId = "";
  let seq = 0;
  let events: Event[] = [];
  let chars = 0;
  let timer: ReturnType<typeof setTimeout> | null = null;
  let retry: ReturnType<typeof setTimeout> | null = null;
  const pending: Batch[] = [];
  let sending: Promise<void> | null = null;

  async function deliver(batch: Batch): Promise<boolean> {
    try {
      const reply = await chrome.runtime.sendMessage({ cmd: "bb-rec", recordingId, documentId, ...batch });
      if (reply?.accepted) {
        const at = pending.indexOf(batch);
        if (at >= 0) pending.splice(at, 1);
        return true;
      }
      if (reply?.armed === false) { // a page back from the back/forward cache can outlive the recording
        pending.length = 0;
        end();
      }
    } catch { /* the worker restarts: the batch stays here */ }
    return false;
  }

  /** Sends what waits, in order. */
  function pump(): Promise<void> {
    return (sending ??= (async () => {
      while (pending.length && await deliver(pending[0]));
    })().finally(() => {
      sending = null;
      if (pending.length && !retry) retry = setTimeout(() => { retry = null; void pump(); }, 250);
    }));
  }

  function flush(): Promise<void> {
    if (timer) clearTimeout(timer);
    timer = null;
    if (events.length) pending.push({ seq: ++seq, events });
    events = [];
    chars = 0;
    return pump();
  }

  function emit(event: Event): void {
    let size = sizeOf(event);
    if (size > EVENT_MAX_BYTES) {
      // Nothing could forward it. A marker takes its place, and StudyGaze says that an event is missing.
      const at = event.timestamp;
      event = { type: 5, timestamp: at, data: { tag: "bb-dropped", payload: { reason: "too-large", events: 1, from: at, to: at } } };
      size = 256;
    }
    events.push(event);
    chars += size;
    if (events.length >= 50 || chars >= BATCH_CHARS) void flush();
    else timer ??= setTimeout(() => void flush(), 300);
  }

  function end(): void {
    stopRecord?.();
    stopRecord = undefined;
  }

  window.addEventListener("pagehide", () => {
    if (!stopRecord) return;
    void flush();
    // A page that goes away cannot wait for the batch before. The worker takes each batch once.
    for (const batch of [...pending]) void deliver(batch);
  });
  window.addEventListener("pageshow", (event) => {
    if (event.persisted && stopRecord) record.takeFullSnapshot(true); // back from the cache, as a new part of the replay
  });

  w.__bbRec = {
    /** Whether this recording now runs in the page. */
    start(id: string): boolean {
      if (stopRecord && id === recordingId) return true;
      end();
      recordingId = id;
      documentId = crypto.randomUUID();
      seq = 0;
      pending.length = 0;
      stopRecord = record({
        emit: emit as (event: unknown) => void,
        checkoutEveryNms: 5 * 60_000, // a whole page now and then bounds what a lost batch can break
        maskAllInputs: true,
        maskTextSelector: '[contenteditable]:not([contenteditable="false"]), [contenteditable]:not([contenteditable="false"]) *',
        sampling: { mousemove: 16 },
      });
      return !!stopRecord;
    },
    /** A whole page now, after StudyBrowser had to leave out events of this recording. */
    snapshot(id: string): void {
      if (!stopRecord || id !== recordingId) return;
      record.takeFullSnapshot(true);
      void flush();
    },
    /** Whether all events of this recording have arrived. */
    async stop(id: string): Promise<boolean> {
      if (id !== recordingId) return true;
      end();
      await Promise.race([flush(), new Promise((resolve) => setTimeout(resolve, 2000))]);
      return !pending.length;
    },
  };
})();

/** An event's size as sent. UTF-8 takes up to 3 bytes for each character, so only one that could be too large is
 *  measured exactly; for the others the length does. */
function sizeOf(event: Event): number {
  const json = JSON.stringify(event);
  return json.length * 3 <= EVENT_MAX_BYTES ? json.length : new TextEncoder().encode(json).length;
}
