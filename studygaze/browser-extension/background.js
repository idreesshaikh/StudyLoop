"use strict";
(() => {
  // src/ws-auth.ts
  var WS_AUTH_VERSION = 2;
  var WS_AUTH_FAILED_CLOSE_CODE = 4001;
  var WS_AUTH_TIMEOUT_CLOSE_CODE = 4002;
  var NONCE_RE = /^[0-9a-f]{32,128}$/;
  var MAC_RE = /^[0-9a-f]{64}$/;
  var enc = new TextEncoder();
  function toHex(buf) {
    const b = buf instanceof Uint8Array ? buf : new Uint8Array(buf);
    let s = "";
    for (let i = 0; i < b.length; i++) s += b[i].toString(16).padStart(2, "0");
    return s;
  }
  function newNonce() {
    return toHex(crypto.getRandomValues(new Uint8Array(32)));
  }
  async function hmacHex(token, message) {
    const key = await crypto.subtle.importKey("raw", enc.encode(token), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
    return toHex(await crypto.subtle.sign("HMAC", key, enc.encode(message)));
  }
  function equalHex(a, b) {
    if (a.length !== b.length) return false;
    let diff = 0;
    for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
    return diff === 0;
  }
  var WsAuthClient = class {
    constructor(token) {
      this.token = token;
    }
    token;
    cNonce = newNonce();
    sNonce = "";
    /**
     * Returns the frame to send (the auth reply), "ok" once the server proved itself, or throws with a
     * reason when the peer misbehaves - the caller then closes the socket without sending anything else.
     */
    async step(msg) {
      if (msg?.type === "challenge" && !this.sNonce) {
        if (typeof msg.nonce !== "string" || !NONCE_RE.test(msg.nonce) || msg.nonce === this.cNonce) throw new Error("malformed challenge");
        this.sNonce = msg.nonce;
        const mac = await hmacHex(this.token, `ext|${this.sNonce}|${this.cNonce}`);
        return JSON.stringify({ type: "auth", v: WS_AUTH_VERSION, cNonce: this.cNonce, mac });
      }
      if (msg?.type === "auth-ok" && this.sNonce) {
        if (typeof msg.mac !== "string" || !MAC_RE.test(msg.mac)) throw new Error("malformed server proof");
        const expected = await hmacHex(this.token, `srv|${this.cNonce}|${this.sNonce}`);
        if (!equalHex(expected, msg.mac)) throw new Error("server proof does not match the token");
        return "ok";
      }
      throw new Error(`unexpected ${typeof msg?.type === "string" ? msg.type : "frame"} before authentication`);
    }
  };

  // src/background.ts
  var wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  var messageOf = (error) => error instanceof Error ? error.message : String(error);
  function within(ms, call) {
    return Promise.race([call, wait(ms).then(() => {
      throw new Error("Chrome did not answer in time.");
    })]);
  }
  var INSTANCE_KEY = "bbInstance";
  var BOOT_KEY = "bbBoot";
  var ids = /* @__PURE__ */ new Map();
  function newId(area, key) {
    const id = crypto.randomUUID();
    return area.set({ [key]: id }).then(() => id);
  }
  function idOf(area, key) {
    let id = ids.get(key);
    if (!id) {
      id = area.get(key).then(({ [key]: known }) => typeof known === "string" && /^[0-9a-f-]{36}$/.test(known) ? known : newId(area, key));
      id.catch(() => ids.delete(key));
      ids.set(key, id);
    }
    return id;
  }
  var PING_MS = 2e4;
  var RECONNECT_MIN_MS = 1e3;
  var RECONNECT_MAX_MS = 5e3;
  var AUTH_TIMEOUT_MS = 1e4;
  var AUTH_FAILED_RETRY_MS = 15e3;
  var REPLACED_CLOSE_CODE = 4e3;
  var REPLACED_RETRY_MS = 6e4;
  var COPY_CLOSE_CODE = 4004;
  var ws = null;
  var pendingWs = null;
  var helloSocket = null;
  var connecting = false;
  var pingTimer;
  var reconnectTimer = null;
  var reconnectDelay = RECONNECT_MIN_MS;
  var holdUntil = 0;
  var isOpen = (socket) => !!socket && (socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING);
  function setStatus(bbStatus, bbDetail = "") {
    void chrome.storage.local.set({ bbStatus, bbDetail });
  }
  async function connect() {
    if (connecting || Date.now() < holdUntil || isOpen(ws) || isOpen(pendingWs)) return;
    connecting = true;
    try {
      await connectNow();
    } finally {
      connecting = false;
    }
  }
  function reconnect() {
    ws?.close();
    pendingWs?.close();
    reconnectDelay = RECONNECT_MIN_MS;
    holdUntil = 0;
    void connect();
  }
  function reconnectLater(hold2 = 0) {
    if (hold2) {
      holdUntil = Date.now() + hold2 - 1e3;
      reconnectDelay = hold2;
    }
    if (reconnectTimer) return;
    reconnectTimer = setTimeout(() => {
      reconnectTimer = null;
      void connect();
    }, reconnectDelay);
    reconnectDelay = Math.min(reconnectDelay * 2, RECONNECT_MAX_MS);
  }
  async function connectNow() {
    const { token, port } = await chrome.storage.local.get({ token: "", port: 8765 });
    if (!token) return setStatus("no-token", "Copy the token under StudyBrowser in StudyGaze\u2019s Settings and paste it below.");
    setStatus("connecting");
    const socket = new WebSocket(`ws://127.0.0.1:${port}/ws`);
    pendingWs = socket;
    const auth = new WsAuthClient(String(token));
    let authed = false;
    let authError = null;
    let handshake = Promise.resolve();
    const authTimer = setTimeout(() => {
      authError = "the server did not complete authentication in time";
      socket.close();
    }, AUTH_TIMEOUT_MS);
    const step = async (event) => {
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
      else handshake = handshake.then(() => authed ? receive(socket, event) : step(event));
    };
    socket.onclose = (event) => {
      clearTimeout(authTimer);
      if (pendingWs === socket) {
        pendingWs = null;
        if (ws) return;
        if (authError) {
          setStatus(
            "auth-failed",
            `The program on port ${port} could not prove it knows the token, so nothing was sent to it (${authError}). Check that StudyGaze is open, that it works with StudyBrowser ${"1.0.0"}, and that no other program holds the port. Trying again in ${AUTH_FAILED_RETRY_MS / 1e3} s.`
          );
          reconnectLater(AUTH_FAILED_RETRY_MS);
        } else if (event.code === WS_AUTH_FAILED_CLOSE_CODE) {
          setStatus(
            "token-rejected",
            `Copy the token again under StudyBrowser in StudyGaze\u2019s Settings and paste it below. Trying again in ${AUTH_FAILED_RETRY_MS / 1e3} s.`
          );
          reconnectLater(AUTH_FAILED_RETRY_MS);
        } else if (event.code === WS_AUTH_TIMEOUT_CLOSE_CODE) {
          setStatus("handshake-timeout", "Trying again.");
          reconnectLater();
        } else {
          setStatus("disconnected", "Open StudyGaze. StudyBrowser keeps trying to connect.");
          reconnectLater();
        }
        return;
      }
      if (ws !== socket) return;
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
  async function hello(socket) {
    reconnectDelay = RECONNECT_MIN_MS;
    setStatus("connected");
    await ready();
    const [siteAccess, instance, boot] = await Promise.all([
      hasSiteAccess(),
      idOf(chrome.storage.local, INSTANCE_KEY).catch(() => void 0),
      idOf(chrome.storage.session, BOOT_KEY).catch(() => void 0)
    ]);
    if (ws !== socket || socket.readyState !== WebSocket.OPEN) return;
    socket.send(JSON.stringify({ type: "hello", version: "1.0.0", instance, boot, siteAccess, recording: !!(watch || replay) }));
    helloSocket = socket;
    pumpOutbox();
    clearInterval(pingTimer);
    pingTimer = setInterval(() => {
      if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: "ping" }));
    }, PING_MS);
  }
  async function receive(socket, event) {
    if (ws !== socket) return;
    const message = JSON.parse(event.data);
    if (message.type === "domains") {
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
    let reply;
    try {
      reply = { id: message.id, ok: true, result: await handle(message.method, message.params ?? {}) };
    } catch (error) {
      reply = { id: message.id, ok: false, error: messageOf(error) };
    }
    if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify(reply));
  }
  async function handle(method, params) {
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
        throw new Error(`StudyBrowser ${"1.0.0"} does not know \u201C${method}\u201D.`);
    }
  }
  var MESSAGE_MAX_BYTES = 24 * 1024 * 1024;
  var REPLAY_PART_CHARS = 4 * 1024 * 1024;
  var OUTBOX_MAX_MESSAGES = 1500;
  var OUTBOX_MAX_CHARS = 4 * 1024 * 1024;
  var OUTBOX_KEY = "bb.recordingOutbox.v1";
  var outbox = [];
  var outboxChars = 0;
  var lostRows = 0;
  var outboxWrites = Promise.resolve();
  function saveOutbox() {
    const rows = outbox.filter((held) => held.replay);
    outboxWrites = outboxWrites.catch(() => void 0).then(() => chrome.storage.session.set({ [OUTBOX_KEY]: rows }));
    return outboxWrites;
  }
  function utf8Length(text) {
    let length = text.length;
    for (let i = 0; i < text.length; i++) {
      const code = text.charCodeAt(i);
      if (code >= 128) length += code < 2048 || code >= 55296 && code <= 57343 ? 1 : 2;
    }
    return length;
  }
  function sendNow(json) {
    pumpOutbox();
    if (!ws || ws !== helloSocket || ws.readyState !== WebSocket.OPEN) return false;
    ws.send(json);
    return true;
  }
  function ship(json, replayMeta) {
    if (!sendNow(json)) hold({ json, replay: replayMeta });
  }
  function hold(held) {
    const lose = (gone, at) => {
      if (gone.replay) markLost(gone.replay, at);
      else lostRows++;
    };
    if (held.json.length > OUTBOX_MAX_CHARS) return lose(held, outbox.length);
    outbox.push(held);
    outboxChars += held.json.length;
    while (outbox.length > OUTBOX_MAX_MESSAGES || outboxChars > OUTBOX_MAX_CHARS) {
      let at = outbox.findIndex(({ replay: meta }) => meta && !meta.dropped);
      if (at < 0) at = outbox.findIndex(({ replay: meta }) => !meta);
      if (at < 0) break;
      const [gone] = outbox.splice(at, 1);
      outboxChars -= gone.json.length;
      lose(gone, at);
    }
  }
  function lostEvent(reason, events, from, to) {
    return { type: 5, timestamp: from ?? Date.now(), data: { tag: "bb-dropped", payload: { reason, events, from, to } } };
  }
  function markLost(lost, at) {
    const before = outbox.slice(0, at).findLastIndex(({ replay: meta }) => meta?.dropped && meta.recordingId === lost.recordingId);
    const old = outbox[before];
    const times = [old?.replay?.from, old?.replay?.to, lost.from, lost.to].filter((time) => typeof time === "number");
    const from = times.length ? Math.min(...times) : null;
    const to = times.length ? Math.max(...times) : null;
    const dropped = (old?.replay?.dropped ?? 0) + lost.events;
    const json = replayMessage(lost.recordingId, lost.tabId, [JSON.stringify({ kind: "rrweb", event: lostEvent("disconnected", dropped, from, to) })]);
    outboxChars += json.length - (old?.json.length ?? 0);
    outbox.splice(old ? before : at, old ? 1 : 0, { json, replay: { ...lost, events: 1, from, to, dropped } });
  }
  function pumpOutbox() {
    if (!outbox.length || !ws || ws !== helloSocket || ws.readyState !== WebSocket.OPEN) return;
    const held = outbox;
    outbox = [];
    outboxChars = 0;
    for (const { json } of held) ws.send(json);
    if (lostRows && watch) ws.send(JSON.stringify({ type: "watch", watchId: watch.watchId, entries: [], dropped: lostRows }));
    lostRows = 0;
    void saveOutbox().catch(() => void 0);
    if (held.some(({ replay: meta }) => meta?.dropped && meta.recordingId === replay?.recordingId)) void freshSnapshot();
  }
  function domainsIn(value) {
    return Array.isArray(value) ? value.filter((domain) => typeof domain === "string" && !!domain) : [];
  }
  var matchesFor = (domains) => domains.flatMap((domain) => ["https", "http"].map((scheme) => `${scheme}://*.${domain}/*`));
  function onStudySite(url, domains) {
    try {
      const host = new URL(url ?? "").hostname.toLowerCase();
      return domains.some((domain) => host === domain || host.endsWith(`.${domain}`));
    } catch {
      return false;
    }
  }
  async function hasSiteAccess() {
    const { studyDomains } = await chrome.storage.local.get("studyDomains");
    const origins = matchesFor(domainsIn(studyDomains));
    return !!origins.length && chrome.permissions.contains({ origins }).catch(() => false);
  }
  async function studyTab(domains) {
    const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
    return tab?.id != null && tab.url && onStudySite(tab.url, domains) ? { id: tab.id, url: tab.url } : null;
  }
  async function pageClock(domains) {
    try {
      const tab = await studyTab(domains);
      if (!tab) return null;
      const [sample] = await chrome.scripting.executeScript({
        target: { tabId: tab.id },
        func: () => ({ now: Date.now(), origin: performance.timeOrigin, perf: performance.now() })
      });
      return sample?.result ?? null;
    } catch {
      return null;
    }
  }
  var watch = null;
  var WATCH_KEY = "bb.watch.v2";
  var WATCH_MAX_AGE_MS = 12 * 60 * 6e4;
  var WATCH_SCRIPT = "vendor/bb-watch.js";
  function saveWatch() {
    return chrome.storage.local.set({ [WATCH_KEY]: watch && { ...watch, tabs: [...watch.tabs] } }).catch(() => void 0);
  }
  var restored = null;
  var ready = () => restored ??= restore().catch(() => void 0);
  async function restore() {
    const session = await chrome.storage.session.get([OUTBOX_KEY, REPLAY_KEY]);
    outbox = session[OUTBOX_KEY] ?? [];
    outboxChars = outbox.reduce((sum, { json }) => sum + json.length, 0);
    replay = session[REPLAY_KEY] ?? null;
    const { [WATCH_KEY]: saved } = await chrome.storage.local.get(WATCH_KEY);
    if (!saved) return;
    watch = { ...saved, tabs: new Map(saved.tabs) };
    if (Date.now() - saved.startedAt > WATCH_MAX_AGE_MS || !await hasSiteAccess()) await stopWatch();
    else await watchOpenTabs();
  }
  async function showRecording(on2) {
    await chrome.action.setBadgeBackgroundColor({ color: "#8f2f1f" });
    await chrome.action.setBadgeText({ text: on2 ? "REC" : "" });
    await chrome.action.setTitle({ title: on2 ? "StudyGaze is recording this browser\u2019s study sites" : "StudyBrowser" });
  }
  async function startWatch(domains) {
    if (!await hasSiteAccess()) throw new Error("Access to the study\u2019s sites is not granted. Open StudyBrowser\u2019s options and choose Grant Access.");
    const tab = await studyTab(domains);
    if (!tab) throw new Error(`Bring a ${domains.join(" or ")} tab to the front in Chrome, then start again.`);
    await stopWatch();
    const watchId = `w${Date.now().toString(36)}`;
    watch = { watchId, startedAt: Date.now(), domains, tabs: /* @__PURE__ */ new Map() };
    try {
      await within(2e4, watchTab(tab.id));
    } catch {
      throw new Error("Chrome could not start recording the page. Reload it, then start again.");
    }
    await watchOpenTabs();
    return { watchId, tabId: tab.id, url: tab.url };
  }
  async function stopWatch() {
    const tabs = watch?.tabs ?? /* @__PURE__ */ new Map();
    watch = null;
    for (const [tabId, tab] of tabs) {
      void letUnload(tabId, tab);
      chrome.scripting.executeScript({ target: { tabId, allFrames: true }, func: () => {
        window.__bbWatch?.arm(false);
      } }).catch(() => void 0);
    }
    await chrome.scripting.unregisterContentScripts().catch(() => void 0);
    await showRecording(false);
    await saveWatch();
  }
  async function watchOpenTabs() {
    if (!watch) return;
    await chrome.scripting.unregisterContentScripts().catch(() => void 0);
    await chrome.scripting.registerContentScripts([
      { id: "bb-watch", js: [WATCH_SCRIPT], matches: matchesFor(watch.domains), allFrames: true, runAt: "document_start" }
    ]);
    await showRecording(true);
    const opened = (await chrome.tabs.query({})).flatMap((tab) => tab.id != null && onStudySite(tab.url, watch?.domains ?? []) ? [tab.id] : []);
    for (const tabId of [...watch.tabs.keys()].filter((known) => !opened.includes(known))) {
      note(Date.now(), tabId, "closed");
      watch.tabs.delete(tabId);
    }
    for (const tabId of opened) void watchTab(tabId).catch(() => void 0);
    await saveWatch();
  }
  async function watchTab(tabId) {
    takeIn(tabId);
    const target = { tabId, allFrames: true };
    await chrome.scripting.executeScript({ target, files: [WATCH_SCRIPT] });
    await chrome.scripting.executeScript({ target, func: () => {
      window.__bbWatch?.arm(true);
    } });
  }
  function takeIn(tabId) {
    if (!watch || watch.tabs.has(tabId)) return;
    watch.tabs.set(tabId, { kept: false });
    void keepLoaded(tabId).catch(() => void 0);
    void saveWatch();
  }
  async function keepLoaded(tabId) {
    const tab = watch?.tabs.get(tabId);
    if (!tab || tab.kept || !(await chrome.tabs.get(tabId)).autoDiscardable) return;
    tab.kept = true;
    await chrome.tabs.update(tabId, { autoDiscardable: false });
    if (watch?.tabs.get(tabId) === tab) await saveWatch();
    else await letUnload(tabId, tab);
  }
  async function letUnload(tabId, tab) {
    if (tab.kept) await chrome.tabs.update(tabId, { autoDiscardable: true }).catch(() => void 0);
  }
  function note(t, tabId, k, more = {}) {
    if (watch?.tabs.has(tabId)) ship(JSON.stringify({ type: "watch", watchId: watch.watchId, tabId, entries: [{ t, k, ...more }] }));
  }
  var replay = null;
  var REPLAY_KEY = "bb.replay.v2";
  var BATCHES_KEPT = 512;
  function saveReplay() {
    return chrome.storage.session.set({ [REPLAY_KEY]: replay }).catch(() => void 0);
  }
  async function startReplay(tabId, recordingId) {
    if (!watch) throw new Error("The replay needs a running recording.");
    await stopReplay();
    replay = { recordingId, tabId, domains: watch.domains, batches: [] };
    if (!await injectReplay()) {
      replay = null;
      throw new Error("Chrome could not record the page for the replay.");
    }
    await saveReplay();
  }
  async function injectReplay() {
    const wanted = replay;
    if (!wanted) return false;
    const target = { tabId: wanted.tabId };
    return within(8e3, (async () => {
      if (!onStudySite((await chrome.tabs.get(wanted.tabId)).url, wanted.domains)) return false;
      await chrome.scripting.executeScript({ target, files: ["vendor/rrweb-record.js"] });
      if (replay !== wanted) return false;
      const [started] = await chrome.scripting.executeScript({
        target,
        func: (id) => !!window.__bbRec?.start(id),
        args: [wanted.recordingId]
      });
      return !!started?.result;
    })()).catch(() => false);
  }
  async function stopReplay() {
    const stopped = replay;
    if (!stopped) return true;
    const { tabId, recordingId } = stopped;
    let complete = true;
    if (await chrome.tabs.get(tabId).catch(() => null)) {
      complete = await within(3e3, chrome.scripting.executeScript({
        target: { tabId },
        func: (id) => window.__bbRec?.stop(id),
        args: [recordingId]
      })).then(([reply]) => reply?.result !== false, () => false);
    }
    replay = null;
    await saveReplay();
    return complete;
  }
  async function freshSnapshot() {
    if (!replay) return;
    await chrome.scripting.executeScript({
      target: { tabId: replay.tabId },
      func: (id) => {
        window.__bbRec?.snapshot(id);
      },
      args: [replay.recordingId]
    }).catch(() => void 0);
  }
  function replayMessage(recordingId, tabId, entries) {
    return `${JSON.stringify({ type: "capture", stream: "session", recordingId, tabId }).slice(0, -1)},"entries":[${entries.join(",")}]}`;
  }
  function shipReplay(recordingId, tabId, events) {
    const room = MESSAGE_MAX_BYTES - 1e3;
    let entries = [];
    let times = [];
    let chars = 0;
    const send = () => {
      if (!entries.length) return;
      ship(replayMessage(recordingId, tabId, entries), {
        recordingId,
        tabId,
        events: entries.length,
        from: times.length ? Math.min(...times) : null,
        to: times.length ? Math.max(...times) : null
      });
      entries = [];
      times = [];
      chars = 0;
    };
    for (const event of events) {
      const at = Number.isFinite(event?.timestamp) ? event.timestamp : null;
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
  function on(event, act) {
    event.addListener((...args) => {
      const t = Date.now();
      void ready().then(() => act(t, ...args));
    });
  }
  for (const event of [chrome.runtime.onInstalled, chrome.runtime.onStartup]) {
    event.addListener(() => {
      void chrome.alarms.create("bb-keepalive", { periodInMinutes: 0.5 });
    });
  }
  chrome.alarms.onAlarm.addListener(() => {
    void connect();
  });
  on(chrome.webNavigation.onCommitted, (t, { frameId, tabId, url }) => {
    if (frameId !== 0) return;
    note(t, tabId, "left");
    const tab = watch?.tabs.get(tabId);
    if (!watch || !tab || onStudySite(url, watch.domains)) return;
    watch.tabs.delete(tabId);
    void letUnload(tabId, tab);
    void saveWatch();
  });
  for (const event of [chrome.webNavigation.onHistoryStateUpdated, chrome.webNavigation.onReferenceFragmentUpdated]) {
    on(event, (_, { frameId, tabId, url, timeStamp }) => {
      if (frameId === 0 && watch && onStudySite(url, watch.domains)) note(Math.round(timeStamp), tabId, "nav", { url, via: "hint" });
    });
  }
  on(chrome.tabs.onRemoved, (t, tabId) => {
    note(t, tabId, "closed");
    if (watch?.tabs.delete(tabId)) void saveWatch();
  });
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
    }, () => void 0);
  });
  on(chrome.tabs.onUpdated, (t, tabId, info) => {
    const { frozen, discarded, status } = info;
    if (discarded) note(t, tabId, "discarded");
    else if (typeof frozen === "boolean") note(t, tabId, frozen ? "frozen" : "unfrozen");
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
  chrome.runtime.onMessage.addListener((message, sender, answer) => {
    const tabId = sender.tab?.id;
    if (tabId == null || !["bb-rec", "bb-watch-hello", "bb-watch"].includes(message?.cmd)) return false;
    void ready().then(async () => {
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
      if (message.cmd === "bb-watch-hello") {
        if (recorded && sender.frameId === 0) takeIn(tabId);
        return answer({ armed: recorded && !!watch?.tabs.has(tabId) });
      }
      if (!recorded) return answer({ shipped: false, armed: false });
      const rows = message.events;
      const zoom = rows.some(({ k }) => k === "layout") ? await chrome.tabs.getZoom(tabId).catch(() => void 0) : void 0;
      const json = JSON.stringify({
        type: "watch",
        watchId: watch?.watchId,
        tabId,
        // Chrome numbers the top frame of a page that is being replaced like a subframe, so the page says which it is.
        frameId: message.top ? 0 : sender.frameId,
        // The address the page was loaded at, which a route change within it does not alter.
        entries: rows.map((row) => ({ ...row, url: sender.url, ...row.k === "layout" ? { zoom } : {} })),
        dropped: message.dropped
      });
      if (message.final) ship(json);
      answer({ shipped: message.final || sendNow(json), armed: true });
    }).catch(() => answer({ accepted: false, shipped: false, armed: true }));
    return true;
  });
  void ready();
  void connect();
})();
