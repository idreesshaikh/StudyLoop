/// <reference types="chrome" />
// StudyBrowser's service worker. It keeps one connection to StudyGaze, a WebSocket on this computer opened with a token.
// While StudyGaze records, it passes on what the pages on the study's sites report (watch-entry.ts) and can record one
// tab for a replay (rrweb-record-entry.ts). Chrome stops and restarts this worker when it likes, so what must survive
// that is kept in chrome.storage.
import { WsAuthClient, WS_AUTH_FAILED_CLOSE_CODE, WS_AUTH_TIMEOUT_CLOSE_CODE } from "./ws-auth";

declare const __BB_VERSION__: string; // package.json's version, put in by build.mjs

type Row = Record<string, unknown>;

const wait = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));
const messageOf = (error: unknown) => (error instanceof Error ? error.message : String(error));

/** No chrome.* call is sure to end: a page that shows a JavaScript dialog or hangs holds executeScript up. */
function within<T>(ms: number, call: Promise<T>): Promise<T> {
  return Promise.race([call, wait(ms).then((): never => { throw new Error("Chrome did not answer in time."); })]);
}

// ---------- which StudyBrowser this is ----------
// One id for each install, so for each Chrome profile: StudyGaze lets only the install a recording started in resume it,
// so StudyBrowser in a second profile cannot take a session over while this one reconnects. And one id for each run of
// this browser, in storage.session, which outlives the worker but not the browser: with it StudyGaze tells the browser a
// recording started in from a copy of its profile, which has the same install id (BrowserBridge.probeCopy).
const INSTANCE_KEY = "bbInstance";
const BOOT_KEY = "bbBoot";
const ids = new Map<string, Promise<string>>();

function newId(area: chrome.storage.StorageArea, key: string): Promise<string> {
  const id = crypto.randomUUID();
  return area.set({ [key]: id }).then(() => id);
}

function idOf(area: chrome.storage.StorageArea, key: string): Promise<string> {
  let id = ids.get(key);
  if (!id) {
    id = area.get(key).then(({ [key]: known }) =>
      (typeof known === "string" && /^[0-9a-f-]{36}$/.test(known) ? known : newId(area, key)));
    id.catch(() => ids.delete(key));
    ids.set(key, id);
  }
  return id;
}

// ---------- the connection ----------

const PING_MS = 20_000; // traffic keeps Chrome from stopping the worker
const RECONNECT_MIN_MS = 1_000;
const RECONNECT_MAX_MS = 5_000;
const AUTH_TIMEOUT_MS = 10_000;
const AUTH_FAILED_RETRY_MS = 15_000;
// StudyGaze closes with 4000 when another StudyBrowser holds the connection or a recording. Trying again at once would
// only be turned away again.
const REPLACED_CLOSE_CODE = 4000;
const REPLACED_RETRY_MS = 60_000;
// StudyGaze closes with 4004 when this install id is connected from another browser that still answers: the profile was
// copied, id and all (COPY_CLOSE_CODE in src/main/browser-bridge.ts). The copy then makes an id of its own.
const COPY_CLOSE_CODE = 4004;

/** The connection, once StudyGaze has proved it knows the token. */
let ws: WebSocket | null = null;
/** One that is opening or still proving it. Kept apart, so nothing can be sent to a program that merely holds the port. */
let pendingWs: WebSocket | null = null;
/** The connection hello went out on. Nothing is sent before it: hello says which install this is. */
let helloSocket: WebSocket | null = null;
let connecting = false; // connect() looks at the sockets before it awaits, so two calls at once would open two
let pingTimer: ReturnType<typeof setInterval> | undefined;
let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
let reconnectDelay = RECONNECT_MIN_MS;
let holdUntil = 0; // turned away: the alarm must not try again before this

const isOpen = (socket: WebSocket | null) =>
  !!socket && (socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING);

/** Shown on the options page, which has the words for each status. */
function setStatus(bbStatus: string, bbDetail = ""): void {
  void chrome.storage.local.set({ bbStatus, bbDetail });
}

async function connect(): Promise<void> {
  if (connecting || Date.now() < holdUntil || isOpen(ws) || isOpen(pendingWs)) return;
  connecting = true;
  try {
    await connectNow();
  } finally {
    connecting = false;
  }
}

/** Drops the connection and makes a new one at once: the token, the port or the site access changed. */
function reconnect(): void {
  ws?.close();
  pendingWs?.close();
  reconnectDelay = RECONNECT_MIN_MS;
  holdUntil = 0;
  void connect();
}

function reconnectLater(hold = 0): void {
  if (hold) {
    holdUntil = Date.now() + hold - 1_000;
    reconnectDelay = hold;
  }
  if (reconnectTimer) return;
  reconnectTimer = setTimeout(() => {
    reconnectTimer = null;
    void connect();
  }, reconnectDelay);
  reconnectDelay = Math.min(reconnectDelay * 2, RECONNECT_MAX_MS);
}

async function connectNow(): Promise<void> {
  const { token, port } = await chrome.storage.local.get({ token: "", port: 8765 });
  if (!token) return setStatus("no-token", "Copy the token under StudyBrowser in StudyGaze’s Settings and paste it below.");
  setStatus("connecting");
  // The token is never sent: StudyGaze must first prove that it knows it (ws-auth.ts).
  const socket = new WebSocket(`ws://127.0.0.1:${port}/ws`);
  pendingWs = socket;
  const auth = new WsAuthClient(String(token));
  let authed = false;
  let authError: string | null = null;
  // Handled strictly in order: a call sent right after auth-ok must not be judged while auth-ok is still being verified.
  let handshake: Promise<void> = Promise.resolve();
  const authTimer = setTimeout(() => {
    authError = "the server did not complete authentication in time";
    socket.close();
  }, AUTH_TIMEOUT_MS);

  const step = async (event: MessageEvent) => {
    if (authError || pendingWs !== socket) return;
    try {
      const answer = await auth.step(JSON.parse(String(event.data)));
      if (answer !== "ok") {
        if (socket.readyState === WebSocket.OPEN) socket.send(answer);
        return;
      }
      authed = true;
      clearTimeout(authTimer);
      pendingWs = null;
      ws = socket;
      await hello(socket);
    } catch (error) {
      authError = messageOf(error);
      socket.close();
    }
  };

  socket.onmessage = (event) => {
    if (authed) void receive(socket, event);
    else handshake = handshake.then(() => (authed ? receive(socket, event) : step(event)));
  };

  socket.onclose = (event) => {
    clearTimeout(authTimer);
    if (pendingWs === socket) {
      pendingWs = null;
      if (ws) return; // a newer connection already took over
      if (authError) {
        setStatus("auth-failed",
          `The program on port ${port} could not prove it knows the token, so nothing was sent to it (${authError}). ` +
          `Check that StudyGaze is open, that it works with StudyBrowser ${__BB_VERSION__}, and that no other program holds ` +
          `the port. Trying again in ${AUTH_FAILED_RETRY_MS / 1000} s.`);
        reconnectLater(AUTH_FAILED_RETRY_MS);
      } else if (event.code === WS_AUTH_FAILED_CLOSE_CODE) {
        setStatus("token-rejected",
          `Copy the token again under StudyBrowser in StudyGaze’s Settings and paste it below. ` +
          `Trying again in ${AUTH_FAILED_RETRY_MS / 1000} s.`);
        reconnectLater(AUTH_FAILED_RETRY_MS);
      } else if (event.code === WS_AUTH_TIMEOUT_CLOSE_CODE) {
        setStatus("handshake-timeout", "Trying again."); // the answer came too late, which says nothing about the token
        reconnectLater();
      } else {
        setStatus("disconnected", "Open StudyGaze. StudyBrowser keeps trying to connect.");
        reconnectLater();
      }
      return;
    }
    if (ws !== socket) return; // one that was replaced must not disturb the live one
    clearInterval(pingTimer);
    ws = null;
    if (event.code === COPY_CLOSE_CODE) ids.set(INSTANCE_KEY, newId(chrome.storage.local, INSTANCE_KEY));
    if (event.code === REPLACED_CLOSE_CODE || event.code === COPY_CLOSE_CODE) {
      setStatus("replaced", `${event.reason || "StudyBrowser in another Chrome profile or browser holds the connection"}. Trying again in 60 s.`);
      reconnectLater(REPLACED_RETRY_MS);
    } else {
      setStatus("disconnected", "Open StudyGaze. StudyBrowser keeps trying to connect.");
      reconnectLater();
    }
  };
}

/** Says who this is and what is still being recorded, on every connection: StudyGaze or this worker may have restarted. */
async function hello(socket: WebSocket): Promise<void> {
  reconnectDelay = RECONNECT_MIN_MS;
  setStatus("connected");
  await ready();
  const [siteAccess, instance, boot] = await Promise.all([hasSiteAccess(),
    idOf(chrome.storage.local, INSTANCE_KEY).catch(() => undefined), idOf(chrome.storage.session, BOOT_KEY).catch(() => undefined)]);
  if (ws !== socket || socket.readyState !== WebSocket.OPEN) return; // it closed meanwhile, and onclose tries again
  socket.send(JSON.stringify({ type: "hello", version: __BB_VERSION__, instance, boot, siteAccess, recording: !!(watch || replay) }));
  helloSocket = socket;
  pumpOutbox();
  clearInterval(pingTimer);
  pingTimer = setInterval(() => {
    if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: "ping" }));
  }, PING_MS);
}

async function receive(socket: WebSocket, event: MessageEvent): Promise<void> {
  if (ws !== socket) return;
  const message = JSON.parse(event.data);
  if (message.type === "domains") {
    // An update of StudyGaze puts a newer StudyBrowser into its folder. Chrome goes on running this one until it is
    // reloaded: done here once for each version, as Chrome may have loaded another folder than the updated one.
    if (typeof message.version === "string" && !watch && !replay) {
      const { reloadedFor } = await chrome.storage.local.get("reloadedFor");
      if (reloadedFor !== message.version) {
        await chrome.storage.local.set({ reloadedFor: message.version });
        return chrome.runtime.reload();
      }
    }
    await chrome.storage.local.set({ studyDomains: domainsIn(message.domains) });
    const granted = await hasSiteAccess();
    if (ws === socket) socket.send(JSON.stringify({ type: "siteAccess", granted }));
    return;
  }
  if (!message.id) return;
  let reply: Row;
  try {
    reply = { id: message.id, ok: true, result: await handle(message.method, message.params ?? {}) };
  } catch (error) {
    reply = { id: message.id, ok: false, error: messageOf(error) };
  }
  if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify(reply));
}

/** Everything StudyGaze can ask for. */
async function handle(method: string, params: any): Promise<unknown> {
  await ready();
  switch (method) {
    case "clock_sync":
      return { page: await pageClock(domainsIn(params.allowlist)) };
    case "watch_start":
      return startWatch(domainsIn(params.allowlist));
    case "watch_stop":
      return stopWatch();
    case "session_record_start":
      return startReplay(params.tabId, params.recordingId);
    case "session_record_stop":
      return { complete: await stopReplay() };
    default:
      throw new Error(`StudyBrowser ${__BB_VERSION__} does not know “${method}”.`);
  }
}

// ---------- what is held while StudyGaze is away ----------

// StudyGaze reads messages up to 24 MB of UTF-8 (MESSAGE_MAX_BYTES in src/main/browser-bridge.ts) and closes the
// connection on a larger one, so a replay batch goes out in parts of about 4 MB.
const MESSAGE_MAX_BYTES = 24 * 1024 * 1024;
const REPLAY_PART_CHARS = 4 * 1024 * 1024;
const OUTBOX_MAX_MESSAGES = 1_500;
const OUTBOX_MAX_CHARS = 4 * 1024 * 1024;
const OUTBOX_KEY = "bb.recordingOutbox.v1";

/** Which rrweb events a replay message holds, so a dropped one can be counted and marked without parsing it. */
interface ReplayMeta {
  recordingId: string;
  tabId: number;
  events: number;
  from: number | null;
  to: number | null;
  /** On a marker: how many events are missing where it stands. */
  dropped?: number;
}
interface Held {
  json: string;
  replay?: ReplayMeta;
}

let outbox: Held[] = [];
let outboxChars = 0;
let lostRows = 0;
let outboxWrites: Promise<void> = Promise.resolve();

/** The replay's part is kept through a restart of the worker: the page was told it is safe here. */
function saveOutbox(): Promise<void> {
  const rows = outbox.filter((held) => held.replay);
  outboxWrites = outboxWrites.catch(() => undefined).then(() => chrome.storage.session.set({ [OUTBOX_KEY]: rows }));
  return outboxWrites;
}

/** UTF-8 length of a string from JSON.stringify, which leaves no lone surrogates, without encoding it. */
function utf8Length(text: string): number {
  let length = text.length;
  for (let i = 0; i < text.length; i++) {
    const code = text.charCodeAt(i);
    if (code >= 0x80) length += code < 0x800 || (code >= 0xd800 && code <= 0xdfff) ? 1 : 2;
  }
  return length;
}

/** Sends a message if StudyGaze is there, after what is held. */
function sendNow(json: string): boolean {
  pumpOutbox();
  if (!ws || ws !== helloSocket || ws.readyState !== WebSocket.OPEN) return false;
  ws.send(json);
  return true;
}

function ship(json: string, replayMeta?: ReplayMeta): void {
  if (!sendNow(json)) hold({ json, replay: replayMeta });
}

/**
 * Holds a message until StudyGaze is back. The outbox is bounded, as a long outage would otherwise fill the worker's
 * memory. The oldest of the replay goes first: a marker stands in for it, so StudyGaze learns how much is missing and
 * where, and the page takes a fresh snapshot (pumpOutbox). A row of the trace goes only when no replay is left.
 */
function hold(held: Held): void {
  const lose = (gone: Held, at: number) => {
    if (gone.replay) markLost(gone.replay, at);
    else lostRows++;
  };
  if (held.json.length > OUTBOX_MAX_CHARS) return lose(held, outbox.length); // it would push everything else out
  outbox.push(held);
  outboxChars += held.json.length;
  while (outbox.length > OUTBOX_MAX_MESSAGES || outboxChars > OUTBOX_MAX_CHARS) {
    let at = outbox.findIndex(({ replay: meta }) => meta && !meta.dropped);
    if (at < 0) at = outbox.findIndex(({ replay: meta }) => !meta);
    if (at < 0) break; // only markers
    const [gone] = outbox.splice(at, 1);
    outboxChars -= gone.json.length;
    lose(gone, at);
  }
}

/** The rrweb custom event that stands where the replay is missing events; StudyGaze counts it (replayLost). */
function lostEvent(reason: "disconnected" | "too-large", events: number, from: number | null, to: number | null) {
  return { type: 5, timestamp: from ?? Date.now(), data: { tag: "bb-dropped", payload: { reason, events, from, to } } };
}

/** Adds a dropped message to the recording's marker before `at`, or puts a new marker there. */
function markLost(lost: ReplayMeta, at: number): void {
  const before = outbox.slice(0, at).findLastIndex(({ replay: meta }) => meta?.dropped && meta.recordingId === lost.recordingId);
  const old = outbox[before];
  const times = [old?.replay?.from, old?.replay?.to, lost.from, lost.to].filter((time): time is number => typeof time === "number");
  const from = times.length ? Math.min(...times) : null;
  const to = times.length ? Math.max(...times) : null;
  const dropped = (old?.replay?.dropped ?? 0) + lost.events;
  const json = replayMessage(lost.recordingId, lost.tabId, [JSON.stringify({ kind: "rrweb", event: lostEvent("disconnected", dropped, from, to) })]);
  outboxChars += json.length - (old?.json.length ?? 0);
  outbox.splice(old ? before : at, old ? 1 : 0, { json, replay: { ...lost, events: 1, from, to, dropped } });
}

function pumpOutbox(): void {
  if (!outbox.length || !ws || ws !== helloSocket || ws.readyState !== WebSocket.OPEN) return;
  const held = outbox;
  outbox = [];
  outboxChars = 0;
  for (const { json } of held) ws.send(json);
  if (lostRows && watch) ws.send(JSON.stringify({ type: "watch", watchId: watch.watchId, entries: [], dropped: lostRows }));
  lostRows = 0;
  void saveOutbox().catch(() => undefined);
  if (held.some(({ replay: meta }) => meta?.dropped && meta.recordingId === replay?.recordingId)) void freshSnapshot();
}

// ---------- the study's sites ----------

function domainsIn(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((domain): domain is string => typeof domain === "string" && !!domain) : [];
}

const matchesFor = (domains: string[]) => domains.flatMap((domain) => ["https", "http"].map((scheme) => `${scheme}://*.${domain}/*`));

function onStudySite(url: string | undefined, domains: string[]): boolean {
  try {
    const host = new URL(url ?? "").hostname.toLowerCase();
    return domains.some((domain) => host === domain || host.endsWith(`.${domain}`));
  } catch {
    return false;
  }
}

async function hasSiteAccess(): Promise<boolean> {
  const { studyDomains } = await chrome.storage.local.get("studyDomains");
  const origins = matchesFor(domainsIn(studyDomains));
  return !!origins.length && chrome.permissions.contains({ origins }).catch(() => false);
}

/** The tab in front, if it shows one of the study's sites. */
async function studyTab(domains: string[]): Promise<{ id: number; url: string } | null> {
  const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  return tab?.id != null && tab.url && onStudySite(tab.url, domains) ? { id: tab.id, url: tab.url } : null;
}

/** The clocks of the page in front, which put the pages' own times on the study's clock. Null without a study page. */
async function pageClock(domains: string[]): Promise<{ now: number; origin: number; perf: number } | null> {
  try {
    const tab = await studyTab(domains);
    if (!tab) return null;
    const [sample] = await chrome.scripting.executeScript({
      target: { tabId: tab.id }, func: () => ({ now: Date.now(), origin: performance.timeOrigin, perf: performance.now() }),
    });
    return sample?.result ?? null;
  } catch {
    return null;
  }
}

// ---------- the trace: every tab on the study's sites ----------

interface Watch {
  watchId: string;
  startedAt: number;
  domains: string[];
  /** The tabs that show one of the sites; `kept` when this recording keeps Chrome from unloading the tab. */
  tabs: Map<number, { kept: boolean }>;
}
let watch: Watch | null = null;
const WATCH_KEY = "bb.watch.v2";
const WATCH_MAX_AGE_MS = 12 * 60 * 60_000; // one nobody stopped, such as after a crash, ends by itself
const WATCH_SCRIPT = "vendor/bb-watch.js";

/** In storage.local: it must outlive a reload of the extension and a restart of Chrome in the middle of a session. */
function saveWatch(): Promise<void> {
  return chrome.storage.local.set({ [WATCH_KEY]: watch && { ...watch, tabs: [...watch.tabs] } }).catch(() => undefined);
}

let restored: Promise<void> | null = null;
/** Resolves once a restarted worker knows again what it was recording. Everything that reads that waits for it. */
const ready = (): Promise<void> => (restored ??= restore().catch(() => undefined));

async function restore(): Promise<void> {
  const session = await chrome.storage.session.get<{ [OUTBOX_KEY]?: Held[]; [REPLAY_KEY]?: Replay }>([OUTBOX_KEY, REPLAY_KEY]);
  outbox = session[OUTBOX_KEY] ?? [];
  outboxChars = outbox.reduce((sum, { json }) => sum + json.length, 0);
  replay = session[REPLAY_KEY] ?? null;
  const { [WATCH_KEY]: saved } = await chrome.storage.local.get<{ [WATCH_KEY]?: Omit<Watch, "tabs"> & { tabs: [number, { kept: boolean }][] } }>(WATCH_KEY);
  if (!saved) return;
  watch = { ...saved, tabs: new Map(saved.tabs) };
  if (Date.now() - saved.startedAt > WATCH_MAX_AGE_MS || !(await hasSiteAccess())) await stopWatch();
  else await watchOpenTabs();
}

async function showRecording(on: boolean): Promise<void> {
  await chrome.action.setBadgeBackgroundColor({ color: "#8f2f1f" });
  await chrome.action.setBadgeText({ text: on ? "REC" : "" });
  await chrome.action.setTitle({ title: on ? "StudyGaze is recording this browser’s study sites" : "StudyBrowser" });
}

async function startWatch(domains: string[]): Promise<{ watchId: string; tabId: number; url: string }> {
  if (!(await hasSiteAccess())) throw new Error("Access to the study’s sites is not granted. Open StudyBrowser’s options and choose Grant Access.");
  const tab = await studyTab(domains);
  if (!tab) throw new Error(`Bring a ${domains.join(" or ")} tab to the front in Chrome, then start again.`);
  await stopWatch();
  const watchId = `w${Date.now().toString(36)}`;
  watch = { watchId, startedAt: Date.now(), domains, tabs: new Map() };
  try {
    await within(20_000, watchTab(tab.id)); // Chrome waits for a page that still loads
  } catch {
    throw new Error("Chrome could not start recording the page. Reload it, then start again.");
  }
  await watchOpenTabs();
  return { watchId, tabId: tab.id, url: tab.url };
}

async function stopWatch(): Promise<void> {
  const tabs = watch?.tabs ?? new Map();
  watch = null;
  for (const [tabId, tab] of tabs) {
    void letUnload(tabId, tab);
    chrome.scripting.executeScript({ target: { tabId, allFrames: true }, func: () => { (window as any).__bbWatch?.arm(false); } })
      .catch(() => undefined); // a closed tab needs no telling
  }
  await chrome.scripting.unregisterContentScripts().catch(() => undefined);
  await showRecording(false);
  await saveWatch();
}

/** Records the study tabs that are open, and registers the page script for those to come. */
async function watchOpenTabs(): Promise<void> {
  if (!watch) return;
  await chrome.scripting.unregisterContentScripts().catch(() => undefined);
  await chrome.scripting.registerContentScripts([
    { id: "bb-watch", js: [WATCH_SCRIPT], matches: matchesFor(watch.domains), allFrames: true, runAt: "document_start" },
  ]);
  await showRecording(true);
  // Chrome gives its tabs new ids when it restarts.
  const opened = (await chrome.tabs.query({})).flatMap((tab) => (tab.id != null && onStudySite(tab.url, watch?.domains ?? []) ? [tab.id] : []));
  for (const tabId of [...watch.tabs.keys()].filter((known) => !opened.includes(known))) {
    note(Date.now(), tabId, "closed"); // while this worker was stopped: closing the tab is what started it again
    watch.tabs.delete(tabId);
  }
  for (const tabId of opened) void watchTab(tabId).catch(() => undefined);
  await saveWatch();
}

/** Starts the page script in a tab that is already open. */
async function watchTab(tabId: number): Promise<void> {
  takeIn(tabId);
  const target = { tabId, allFrames: true };
  await chrome.scripting.executeScript({ target, files: [WATCH_SCRIPT] });
  // A page that asked before this recording began was told no, and sleeps.
  await chrome.scripting.executeScript({ target, func: () => { (window as any).__bbWatch?.arm(true); } });
}

function takeIn(tabId: number): void {
  if (!watch || watch.tabs.has(tabId)) return;
  watch.tabs.set(tabId, { kept: false });
  void keepLoaded(tabId).catch(() => undefined);
  void saveWatch();
}

/** Chrome's Memory Saver unloads tabs it judges idle, and with one the chat it was showing would go. Only a tab Chrome
 *  could unload is changed, and only that one is changed back (letUnload). */
async function keepLoaded(tabId: number): Promise<void> {
  const tab = watch?.tabs.get(tabId);
  if (!tab || tab.kept || !(await chrome.tabs.get(tabId)).autoDiscardable) return;
  tab.kept = true;
  await chrome.tabs.update(tabId, { autoDiscardable: false });
  if (watch?.tabs.get(tabId) === tab) await saveWatch();
  else await letUnload(tabId, tab); // the recording stopped meanwhile
}

async function letUnload(tabId: number, tab: { kept: boolean }): Promise<void> {
  if (tab.kept) await chrome.tabs.update(tabId, { autoDiscardable: true }).catch(() => undefined);
}

/** A row only this worker can see. (The pages keep their own rows until StudyGaze has them.) */
function note(t: number, tabId: number, k: string, more: Row = {}): void {
  if (watch?.tabs.has(tabId)) ship(JSON.stringify({ type: "watch", watchId: watch.watchId, tabId, entries: [{ t, k, ...more }] }));
}

// ---------- the replay: one tab, with rrweb ----------

interface Replay {
  recordingId: string;
  tabId: number;
  domains: string[];
  /** The batches taken so far: a page sends one again when it did not hear that it arrived. */
  batches: string[];
}
let replay: Replay | null = null;
const REPLAY_KEY = "bb.replay.v2";
const BATCHES_KEPT = 512;

/** In storage.session: a recording belongs to a page that is open, not to the next run of Chrome. */
function saveReplay(): Promise<void> {
  return chrome.storage.session.set({ [REPLAY_KEY]: replay }).catch(() => undefined);
}

async function startReplay(tabId: number, recordingId: string): Promise<void> {
  if (!watch) throw new Error("The replay needs a running recording.");
  await stopReplay();
  replay = { recordingId, tabId, domains: watch.domains, batches: [] }; // before the page starts, as its first batch holds the whole page
  if (!(await injectReplay())) {
    replay = null;
    throw new Error("Chrome could not record the page for the replay.");
  }
  await saveReplay();
}

/** Starts the recorder in the page the tab shows now. */
async function injectReplay(): Promise<boolean> {
  const wanted = replay;
  if (!wanted) return false;
  const target = { tabId: wanted.tabId };
  return within(8_000, (async () => {
    if (!onStudySite((await chrome.tabs.get(wanted.tabId)).url, wanted.domains)) return false;
    await chrome.scripting.executeScript({ target, files: ["vendor/rrweb-record.js"] });
    if (replay !== wanted) return false; // stopped meanwhile
    const [started] = await chrome.scripting.executeScript({
      target, func: (id: string) => !!(window as any).__bbRec?.start(id), args: [wanted.recordingId],
    });
    return !!started?.result;
  })()).catch(() => false);
}

/** Stops the recorder. Whether its last events arrived. */
async function stopReplay(): Promise<boolean> {
  const stopped = replay;
  if (!stopped) return true;
  const { tabId, recordingId } = stopped;
  let complete = true;
  if (await chrome.tabs.get(tabId).catch(() => null)) { // a closed tab sent its last events as it closed
    complete = await within(3_000, chrome.scripting.executeScript({
      target: { tabId }, func: (id: string) => (window as any).__bbRec?.stop(id) as Promise<boolean> | undefined, args: [recordingId],
    })).then(([reply]) => (reply?.result as unknown) !== false, () => false);
  }
  replay = null;
  await saveReplay();
  return complete;
}

/** After the outbox dropped part of the replay: a whole page now, instead of at the next one the page takes by itself. */
async function freshSnapshot(): Promise<void> {
  if (!replay) return;
  await chrome.scripting.executeScript({
    target: { tabId: replay.tabId }, func: (id: string) => { (window as any).__bbRec?.snapshot(id); }, args: [replay.recordingId],
  }).catch(() => undefined);
}

function replayMessage(recordingId: string, tabId: number, entries: string[]): string {
  return `${JSON.stringify({ type: "capture", stream: "session", recordingId, tabId }).slice(0, -1)},"entries":[${entries.join(",")}]}`;
}

/** Sends a batch of rrweb events in parts of about REPLAY_PART_CHARS: a long chat page's snapshot alone can be several
 *  MB. A marker replaces an event too large for any message, so the session says what is missing. */
function shipReplay(recordingId: string, tabId: number, events: any[]): void {
  const room = MESSAGE_MAX_BYTES - 1_000;
  let entries: string[] = [];
  let times: number[] = [];
  let chars = 0;
  const send = () => {
    if (!entries.length) return;
    ship(replayMessage(recordingId, tabId, entries), { recordingId, tabId, events: entries.length,
      from: times.length ? Math.min(...times) : null, to: times.length ? Math.max(...times) : null });
    entries = [];
    times = [];
    chars = 0;
  };
  for (const event of events) {
    const at = Number.isFinite(event?.timestamp) ? event.timestamp as number : null;
    let entry = JSON.stringify({ kind: "rrweb", event });
    if (entry.length * 3 > room && utf8Length(entry) > room) {
      entry = JSON.stringify({ kind: "rrweb", event: lostEvent("too-large", 1, at, at) });
    }
    if (chars + entry.length > REPLAY_PART_CHARS) send();
    entries.push(entry);
    chars += entry.length + 1;
    if (at !== null) times.push(at);
  }
  send();
}

// ---------- what Chrome reports ----------

/** Runs `act` once the worker knows what it is recording, with the time the event came at. */
function on<A extends unknown[]>(event: { addListener(callback: (...args: A) => void): void }, act: (t: number, ...args: A) => void): void {
  event.addListener((...args) => {
    const t = Date.now();
    void ready().then(() => act(t, ...args));
  });
}

for (const event of [chrome.runtime.onInstalled, chrome.runtime.onStartup]) {
  event.addListener(() => { void chrome.alarms.create("bb-keepalive", { periodInMinutes: 0.5 }); });
}
chrome.alarms.onAlarm.addListener(() => { void connect(); });

// The page is replaced: StudyTrace ends the chat layout it sent. The next page is not named, as it may be any.
on(chrome.webNavigation.onCommitted, (t, { frameId, tabId, url }) => {
  if (frameId !== 0) return;
  note(t, tabId, "left");
  const tab = watch?.tabs.get(tabId);
  if (!watch || !tab || onStudySite(url, watch.domains)) return;
  watch.tabs.delete(tabId); // back on a study site, its page asks to be taken in again
  void letUnload(tabId, tab);
  void saveWatch();
});
// An app that changes its address without loading a page (a chat that gets its own address, a next step, a #part).
for (const event of [chrome.webNavigation.onHistoryStateUpdated, chrome.webNavigation.onReferenceFragmentUpdated]) {
  on(event, (_, { frameId, tabId, url, timeStamp }) => {
    if (frameId === 0 && watch && onStudySite(url, watch.domains)) note(Math.round(timeStamp), tabId, "nav", { url, via: "hint" });
  });
}
// The recording goes on without the tab: a participant can close the last chat and open it again an hour later.
on(chrome.tabs.onRemoved, (t, tabId) => {
  note(t, tabId, "closed");
  if (watch?.tabs.delete(tabId)) void saveWatch();
});
// A page shown from Chrome's prerendering gives its tab another id.
on(chrome.tabs.onReplaced, (t, addedTabId, removedTabId) => {
  if (replay?.tabId === removedTabId) {
    replay.tabId = addedTabId;
    void saveReplay();
  }
  if (!watch?.tabs.has(removedTabId)) return;
  note(t, removedTabId, "closed");
  watch.tabs.delete(removedTabId);
  takeIn(addedTabId);
});
on(chrome.tabs.onActivated, (t, { tabId }) => {
  void chrome.tabs.get(tabId).then(({ url }) => {
    if (watch && onStudySite(url, watch.domains)) note(t, tabId, "visible", { url });
  }, () => undefined);
});
on(chrome.tabs.onUpdated, (t, tabId, info) => {
  // Energy Saver stops the page of a tab that is hidden, silent and busy: a reply that streams in meanwhile is recorded
  // when the tab is shown again, and the marks tell the analysis which times to distrust. (`frozen`: from Chrome 132.)
  const { frozen, discarded, status } = info as typeof info & { frozen?: boolean };
  if (discarded) note(t, tabId, "discarded");
  else if (typeof frozen === "boolean") note(t, tabId, frozen ? "frozen" : "unfrozen");
  // A page that was loaded anew has no recorder.
  if (status === "complete" && replay?.tabId === tabId) void injectReplay();
});

on(chrome.permissions.onAdded, () => reconnect());
on(chrome.permissions.onRemoved, () => {
  replay = null;
  void saveReplay();
  void stopWatch().then(reconnect);
});
chrome.storage.onChanged.addListener((changes, area) => {
  if (area === "local" && (changes.token || changes.port)) reconnect();
});

// ---------- what the pages send ----------

chrome.runtime.onMessage.addListener((message, sender, answer) => {
  const tabId = sender.tab?.id;
  if (tabId == null || !["bb-rec", "bb-watch-hello", "bb-watch"].includes(message?.cmd)) return false;
  void ready().then(async () => {
    // A batch of the replay. The answer means that it is safe here, so the page can let it go.
    if (message.cmd === "bb-rec") {
      if (!replay || message.recordingId !== replay.recordingId) return answer({ accepted: false, armed: false });
      const batch = `${message.documentId}:${message.seq}`;
      if (!replay.batches.includes(batch)) {
        replay.batches = [...replay.batches, batch].slice(-BATCHES_KEPT);
        shipReplay(message.recordingId, tabId, message.events);
        await saveReplay();
      }
      await saveOutbox();
      return answer({ accepted: true, armed: true });
    }

    const recorded = !!watch && onStudySite(sender.url, watch.domains);
    // A page asks whether it is recorded. Any tab on a study site is, also one opened from a bookmark.
    if (message.cmd === "bb-watch-hello") {
      if (recorded && sender.frameId === 0) takeIn(tabId);
      return answer({ armed: recorded && !!watch?.tabs.has(tabId) });
    }

    // A batch of rows. The page keeps them until the answer says that they were sent, except when it is going away.
    if (!recorded) return answer({ shipped: false, armed: false });
    const rows: Row[] = message.events;
    // A layout is in CSS pixels; with the tab's zoom StudyTrace puts it on the screen (watch-entry.ts).
    const zoom = rows.some(({ k }) => k === "layout") ? await chrome.tabs.getZoom(tabId).catch(() => undefined) : undefined;
    const json = JSON.stringify({
      type: "watch",
      watchId: watch?.watchId,
      tabId,
      // Chrome numbers the top frame of a page that is being replaced like a subframe, so the page says which it is.
      frameId: message.top ? 0 : sender.frameId,
      // The address the page was loaded at, which a route change within it does not alter.
      entries: rows.map((row) => ({ ...row, url: sender.url, ...(row.k === "layout" ? { zoom } : {}) })),
      dropped: message.dropped,
    });
    if (message.final) ship(json);
    answer({ shipped: message.final || sendNow(json), armed: true });
  }).catch(() => answer({ accepted: false, shipped: false, armed: true }));
  return true;
});

void ready();
void connect();
