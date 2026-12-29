/* Run's session pane: what was recorded, what is worth a look, and whether the
 * session counts. The server's answers are fixtures routed per page, so each
 * check states exactly what the screen was given. */
export default async function sessionsSurface({ base, study, open, check, expect, shot }) {
  const id = await study("Sessions fixture", { apply: true });
  const conditions = ["Without AI", "With Copilot"];
  const now = new Date().toISOString();
  const old = "2026-10-05T10:40:00Z";
  const sessions = Array.from({ length: 12 }, (_, i) => `P${i + 1}`).map((p, i) => ({
    sessionId: `S-${p}-1`, participantId: p, condition: conditions[i % 2], taskId: "task-a",
    events: 10, metricRows: 0, sourceCounts: { studycode: 6, "task-harness": 4 },
    flaggedEvents: 0, flagKinds: [], missingEvents: p === "P7" ? 2 : 0,
    ended: true, startedAt: "2026-10-05T10:00:00Z", lastReceivedAt: old,
  }));
  sessions.push({ ...sessions[2], sessionId: "S-P3-0", condition: "With Copilot", startedAt: "2026-10-04T10:00:00Z", flaggedEvents: 3, flagKinds: ["task-mismatch"] });
  const status = (over = {}) => ({
    studyId: id, generatedAt: now, conditions, plannedParticipants: 12, plannedSessionsPerParticipant: 1,
    sessions, researchQuestions: [], requiredProducers: ["studycode"],
    producers: { studycode: { source: "studycode", state: "enabled", configured: true, reason: "", executor: "", capabilities: {} } },
    ...over,
  });
  const audit = {
    sessions: sessions.filter((s) => s.condition === "Without AI").map((s) => ({
      sessionId: s.sessionId, participantId: s.participantId, condition: s.condition,
      status: s.participantId === "P5" ? "evidence-of-ai-use" : "no-evidence", counts: s.participantId === "P5" ? { agent_turn: 4 } : {},
      reasons: [s.participantId === "P5" ? "Captured 4 agent_turn event(s)." : "No captured AI signals; external use remains possible."],
      captureComplete: true, captureGaps: [], decision: null,
    })),
    blindSpots: ["Paste alone is ambiguous."], accuracy: "Not measured.",
  };
  const protocol = (over = {}) => ({
    protocolVersion: 1, participants: { design: "between", planned: 12, counterbalanced: false }, conditions,
    measures: [], analysisPlan: [], controlConditions: ["Without AI"], ...over,
  });

  /** Route this study's reads to fixtures. Returns the decisions the page saved. */
  const mock = async (page, { statusDoc = status(), protocolDoc = protocol(), auditDoc = audit, events = [], decided = {} } = {}) => {
    const decisions = { ...decided };
    const json = (body) => (route) => route.request().resourceType() === "document" ? route.continue() : route.fulfill({ json: body() });
    await page.route(`**/studies/${id}/status**`, json(() => statusDoc));
    await page.route(`**/studies/${id}/control-arm-audit**`, json(() => auditDoc));
    await page.route(`${base}/studies/${id}/plan`, json(() => ({ plan: null, protocol: protocolDoc, decisions, aiAccessWarnings: [] })));
    await page.route(`**/studies/${id}/sessions/*/annotation`, async (route) => {
      const body = route.request().postDataJSON();
      const session = decodeURIComponent(new URL(route.request().url()).pathname.split("/").at(-2));
      decisions[session] = { pilot: body.pilot, decision: body.decision, reason: body.reason, decidedBy: "local", updatedAt: new Date().toISOString() };
      await route.fulfill({ json: decisions[session] });
    });
    await page.route(`**/sessions/*/events**`, json(() => events));
    return decisions;
  };
  const runPage = async (options, viewport) => {
    const page = await open(undefined, viewport ? { viewport } : {});
    await mock(page, options);
    await page.goto(`${base}/studies/${id}?tab=run`);
    return page;
  };
  const rows = (page) => page.getByRole("list", { name: "Sessions" }).getByRole("button");
  const cell = (page, participant, position) => rows(page).filter({ hasText: new RegExp(`^${participant}${position ? ` Session ${position}` : "(?!\\d)"}`) });
  const look = (row) => row.getByRole("img", { name: "Needs a look" });
  /** Choose a session, and give its pane. */
  const choose = async (page, participant, position) => {
    await cell(page, participant, position).click();
    return page.getByRole("region", { name: new RegExp(`^${participant} `) });
  };
  const unavailable = (route) => route.request().resourceType() === "document" ? route.continue() : route.fulfill({ status: 503, json: { detail: "The service is restarting. Try again in a moment." } });

  await Promise.all([
    // One person's page never shows another's recording, not even for a moment.
    (async () => {
      const page = await runPage({ events: [{ v: 6, ts: old, mono: 0, sessionId: "S", source: "studycode", participantId: "P", condition: conditions[0], seq: 0, type: "session_start", payload: {}, flags: [] }] });
      const chart = page.getByRole("img", { name: /^Timeline: / });
      await expect(chart).toBeVisible();
      await page.evaluate(() => {
        window.states = [];
        // What changed on the first person's own page, such as a late answer, doesn't count.
        window.addEventListener("click", () => (window.states = []), { capture: true, once: true });
        const shown = document.querySelector("[aria-label='About this session']").parentElement.parentElement;
        new MutationObserver(() => window.states.push(Boolean(document.querySelector("svg[aria-label^='Timeline: ']")))).observe(shown, { childList: true, subtree: true });
      });
      await choose(page, "P7");
      await expect(chart).toBeVisible();
      const states = await page.evaluate(() => window.states);
      check(states[0] === false && states.at(-1) === true, "choosing a session never shows the timeline of the one before it");
    })(),

    // A session from StudyGaze shows what it measured, from its beginning, and gaze outside the limits is worth a look.
    (async () => {
      const recorded = { durationMinutes: 10, gazeLossPct: 6.4, maxDataLossPct: 20, calibrationAccuracyDeg: 0.44, validationAccuracyDeg: 0.4, maxAccuracyDeg: 1, fixations: 1312, fixationMedianMs: 232.6 };
      const gaze = (i, over) => ({ ...sessions[i], recorder: "studygaze", sourceCounts: { "studytrace-questionnaires": 1 }, recorded: { ...recorded, ...over } });
      const page = await runPage({
        statusDoc: status({ sessions: [gaze(0), gaze(1, { gazeLossPct: 40.39 }), { ...gaze(2), withoutValue: ["page parts looked at"] }] }),
        events: [{ v: 6, ts: "2026-10-05T10:09:00Z", sessionId: "S", source: "studytrace-questionnaires", participantId: "P", condition: conditions[0], seq: 0, type: "survey_response", payload: {}, flags: [] }],
      });
      const good = await choose(page, "P1");
      await expect(good).toContainText("Timeline 10 minutes");
      await expect(good.locator("dl")).toHaveText("Eye tracking6.4% lostAccuracy0.44° before, 0.40° afterFixations1,312, median 233 ms");
      await good.getByRole("button", { name: "All events" }).click();
      await expect(page.getByRole("dialog").getByRole("row").nth(1)).toContainText("9:00");
      await page.keyboard.press("Escape");
      check(true, "a StudyGaze session shows its length, gaze and fixations, and its events count from its beginning");
      await expect(await choose(page, "P2")).toContainText("40.4% of gaze lost, over the 20% limit");
      await expect(look(rows(page))).toHaveCount(2);
      await look(rows(page)).last().click();
      await expect(page.locator("section[aria-labelledby^='open-session']")).toContainText(/nothing recorded for page parts looked at/i);
      const asked = await runPage({ statusDoc: status({ sessions: [gaze(0, { aiPrompts: 1 }), gaze(1, { aiPrompts: 3 })].map((s, i) => ({ ...s, condition: conditions[i] })) }) });
      await expect(look(rows(asked))).toHaveCount(1);
      check(true, "prompts to an AI are worth a look only in a condition without AI");
      check(true, "gaze lost over the study's limit is worth a look, and so is a planned measure with nothing recorded");
    })(),

    // What is worth a look is counted once, marked in the list and said in the pane.
    (async () => {
      const page = await runPage();
      await expect(rows(page)).toHaveCount(13);
      await expect(page.getByRole("button", { name: "3 need a look" })).toBeVisible();
      await expect(look(cell(page, "P5"))).toBeVisible();
      await expect(look(rows(page))).toHaveCount(3);
      check(true, "a problem in the recording and a sign of AI use both count as worth a look");
      const names = (await rows(page).allTextContents()).map((text) => text.match(/^P\d+/)[0]);
      check(names.indexOf("P2") < names.indexOf("P10"), "participants are listed in natural order (P2 before P10)");
      await expect(await choose(page, "P7")).toContainText("2 events missing");
      await expect(await choose(page, "P3", 1)).toContainText("3 events from another task");
      await expect(cell(page, "P3", 1)).toContainText(/With Copilot/i);
      check(true, "a participant's sessions are numbered by when they started, not by id");
      const clean = await choose(page, "P1");
      await expect(clean).toContainText("No AI-use signal recorded");
      await expect(clean).toContainText("does not show the participant worked without AI");
      check(!/S-P\d+-\d/.test(await page.locator("main").innerText()), "the page shows no session ids");
      await clean.getByRole("button", { name: "What the recording can’t see" }).click();
      const limits = page.getByRole("dialog", { name: "What the recording can’t see" });
      await expect(limits).toContainText("Paste alone is ambiguous.");
      await expect(limits).toContainText("Error rates: Not measured.");
      check(true, "what the check for AI use can't cover is one click away");
    })(),

    // Choosing a session changes what the pane says, never where anything is.
    (async () => {
      const page = await runPage();
      await expect(cell(page, "P12")).toBeVisible();
      const place = async () => {
        const pane = page.locator("section[aria-labelledby^='open-session']");
        await expect(pane.getByText("No events were recorded")).toBeVisible();
        const box = await pane.boundingBox();
        const timeline = await pane.getByRole("heading", { name: /^Timeline/ }).boundingBox();
        const save = await pane.getByRole("button", { name: "Save decision" }).boundingBox();
        return [box.y, box.height, timeline.y, save.x, save.y].map(Math.round).join();
      };
      const places = [];
      for (const participant of ["P1", "P5", "P7", "P12"]) {
        await choose(page, participant);
        places.push(await place());
      }
      check(new Set(places).size === 1, `the pane, its timeline and its Save button stay in one place (${[...new Set(places)].join(" / ")})`);
      await shot(page, "session-pane");
    })(),

    // A decision: a half-written one survives, a saved one is confirmed in place and leaves nothing to look at.
    (async () => {
      const page = await runPage();
      let pane = await choose(page, "P5");
      const save = pane.getByRole("button", { name: "Save decision" });
      await save.click();
      await expect(pane.getByRole("alert")).toContainText("Write why");
      await expect(pane.getByRole("textbox", { name: "Reason" })).toBeFocused();
      check(true, "a decision without a reason asks for one, and says so once");
      await pane.getByRole("textbox", { name: "Reason" }).fill("Used Copilot against the rule");
      await choose(page, "P3", 2);
      pane = await choose(page, "P5");
      await expect(pane.getByRole("textbox", { name: "Reason" })).toHaveValue("Used Copilot against the rule");
      check(true, "a half-written reason survives opening another session");
      await pane.getByRole("combobox", { name: "In the analysis" }).click();
      await page.getByRole("option", { name: "Exclude" }).click();
      await save.click();
      await expect(pane.getByText("Saved", { exact: true })).toBeVisible();
      await expect(save).toBeFocused();
      await expect(page.getByRole("button", { name: "2 need a look" })).toBeVisible();
      await expect(page.getByText("1 excluded", { exact: true })).toBeVisible();
      await expect(cell(page, "P5")).toContainText("Excluded, ");
      await expect(look(cell(page, "P5"))).toHaveCount(0);
      check(true, "a saved decision is confirmed, keeps focus, and is no longer worth a look");
    })(),

    // Someone who withdraws: every session of theirs is left out, or all their data is deleted.
    (async () => {
      const link = { id: "nine", participantId: "P5", condition: conditions[0], conditionOrder: [conditions[0]], grain: "participant", status: "unredeemed", pilot: false, sessions: 1 };
      let links = [link];
      const page = await open();
      await mock(page);
      await page.route(`**/studies/${id}/enrollment/tokens`, (route) => route.fulfill({ json: links }));
      let gone = "";
      await page.route(`**/studies/${id}/participants/*/data`, (route) => {
        gone = `${route.request().method()} ${new URL(route.request().url()).pathname.split("/").at(-2)}`;
        links = [{ ...link, status: "revoked", dataDeletedAt: now }];
        return route.fulfill({ status: 204, body: "" });
      });
      await page.goto(`${base}/studies/${id}?tab=run`);
      const pane = await choose(page, "P3", 1);
      await pane.getByRole("combobox", { name: "In the analysis" }).click();
      await page.getByRole("option", { name: "Exclude" }).click();
      await pane.getByRole("textbox", { name: "Reason" }).fill("Withdrew");
      await pane.getByRole("button", { name: "Save decision" }).click();
      await expect(pane).toContainText("P3’s other session still counts.");
      await pane.getByRole("button", { name: "Exclude it too" }).click();
      await expect(cell(page, "P3", 2)).toContainText("Excluded, ");
      await expect(pane).not.toContainText("still counts");
      check(true, "leaving out one session of someone says that another still counts, and leaves it out too");
      const search = page.getByRole("searchbox", { name: "Search sessions" }).or(page.getByLabel("Search sessions")).first();
      await search.fill("P5");
      const other = page.getByRole("region", { name: /^P5( |$)/ });
      await expect(other).toBeVisible();
      await expect(search).toBeFocused();
      check(true, "a search opens the first session it finds, and the search keeps the focus");
      await other.getByRole("button", { name: "More for P5" }).click();
      await page.getByRole("menuitem", { name: "Delete all data…" }).click();
      const ask = page.getByRole("dialog", { name: "Delete all of P5’s data?" });
      await expect(ask).toContainText("This can’t be undone.");
      check(gone === "", "nothing is deleted before it is confirmed");
      await ask.getByRole("button", { name: "Delete data" }).click();
      await expect(cell(page, "P5")).toContainText("Data deleted");
      await expect(page.getByText(/^Today at .* StudyLoop only keeps that P5 took part\.$/)).toBeVisible();
      check(gone === "DELETE P5", "someone’s data is deleted, and the list says that they took part");
    })(),

    // What goes wrong in a pilot is what pilots are for: its automatic mark doesn't settle it, the researcher does.
    (async () => {
      const page = await runPage({ decided: { "S-P7-1": { pilot: true, decision: "undecided", reason: "Recorded with a pilot link.", decidedBy: "StudyLoop", updatedAt: now } } });
      await expect(page.getByRole("button", { name: "3 need a look" })).toBeVisible();
      const pane = await choose(page, "P7");
      await expect(pane.getByRole("combobox", { name: "In the analysis" })).toHaveText("Pilot");
      await expect(pane.getByRole("textbox", { name: "Reason" })).toHaveValue("");
      await expect(pane).toContainText("Recorded with a pilot link.");
      await pane.getByRole("textbox", { name: "Reason" }).fill("Wi-Fi dropped twice; the new room is fine");
      const saved = page.waitForRequest((request) => request.method() !== "GET" && request.url().includes("/annotation"));
      await pane.getByRole("button", { name: "Save decision" }).click();
      const { pilot, decision } = (await saved).postDataJSON();
      check(pilot === true && decision === "undecided", "a pilot is saved as a pilot, never as included");
      await expect(page.getByRole("button", { name: "2 need a look" })).toBeVisible();
      check(true, "a pilot's problem is worth a look until the researcher has dealt with it");
    })(),

    // A session with a gap offers the participant's own file; the answer says what it added.
    (async () => {
      const page = await runPage();
      const sent = [];
      await page.route(`**/studies/${id}/recordings`, (route) => {
        sent.push(route.request().headers()["content-type"] ?? "");
        return route.fulfill({ json: { kind: "studycode", sessionId: "S-P7-1", participantId: "P7", added: 7, alreadyHere: 3, unreadableLines: 0 } });
      });
      const pane = await choose(page, "P7");
      await expect(pane).toContainText("adds only the events that never arrived");
      await pane.getByRole("button", { name: "Where is it?" }).click();
      const where = page.getByRole("dialog", { name: "P7’s own recording" });
      await expect(where).toContainText("globalStorage/idreesrazak.studycode/study-data");
      await page.keyboard.press("Escape");
      await pane.getByLabel("This session’s file").setInputFiles({ name: "events.jsonl", mimeType: "application/jsonl", buffer: Buffer.from('{"type":"session_start"}\n') });
      const done = page.getByRole("dialog", { name: "1 file imported" });
      await expect(done).toContainText("7 events added to P7’s session. 3 were already here.");
      await expect(done.getByRole("button", { name: "Done" })).toBeFocused();
      check(sent.length === 1 && sent[0].startsWith("multipart/form-data"), "a session with missing events can be filled from the participant's own recording");
    })(),

    (async () => {
      // A clock set back an hour mid-session; mono keeps rising.
      const at = (iso, mono, seq, type, source = "studycode") => ({ v: 6, ts: iso, mono, sessionId: "S-P7-1", source, participantId: "P7", condition: "Without AI", seq, type, payload: {}, flags: [] });
      const events = [
        at("2026-10-05T10:00:00Z", 0, 0, "session_start"),
        at("2026-10-05T10:01:00Z", 60_000, 1, "edit_burst"),
        at("2026-10-05T09:02:00Z", 120_000, 0, "task_outcome", "task-harness"),
        at("2026-10-05T09:03:00Z", 180_000, 2, "session_end"),
      ];
      const page = await runPage({ events });
      await choose(page, "P7");
      await expect(page.getByRole("img", { name: /^Timeline: VS Code, 3 events; Test runs, 1 event/ })).toBeVisible();
      await expect(page.getByText("The computer’s clock changed during this session.")).toBeVisible();
      const ticks = await page.locator("svg[aria-label^='Timeline'] text").allTextContents();
      check(ticks.includes("0 min") && !ticks.some((t) => /\d:\d\d/.test(t)), "the chart axis counts minutes since the start, not clock times");
      await page.getByRole("button", { name: "All events" }).click();
      const table = page.getByRole("table").filter({ hasText: "Session started" });
      const times = await table.locator("tbody th").allTextContents();
      check(JSON.stringify(times) === JSON.stringify(["+0:00", "+1:00", "+2:00", "+3:00"]), `the table lists events by the steady clock (${times.join(", ")})`);
      const names = await table.locator("tbody td:nth-child(2)").allTextContents();
      check(names[2].startsWith("Test run") && names[3].startsWith("Session ended"), "event names are words");
      await expect(page.getByRole("dialog", { name: "4 events" })).toContainText("Times are from the start of the session, ");
    })(),

    // Time away that the steady clock leaves out: VS Code closed and resumed, a
    // computer that slept, and a break the clock did count.
    ...[
      ["session_resumed", { cause: "crash-recovery", downtimeMs: 1_800_000 }, 90_000, /VS Code was closed for 30 minutes during this session/],
      ["edit_burst", {}, 90_000, /About 30 minutes of this session passed without being timed/],
      ["session_resumed", { cause: "manual" }, 1_890_000, null],
    ].map(async ([type, payload, mono, words]) => {
      const at = (iso, elapsed, seq, kind, body = {}) => ({ v: 6, ts: iso, mono: elapsed, sessionId: "S-P7-1", source: "studycode", participantId: "P7", condition: "Without AI", seq, type: kind, payload: body, flags: [] });
      const events = [
        at("2026-10-05T10:00:00Z", 0, 0, "session_start"),
        at("2026-10-05T10:01:00Z", 60_000, 1, "edit_burst"),
        at("2026-10-05T10:31:30Z", mono, 2, type, payload),
        at("2026-10-05T10:40:30Z", mono + 540_000, 3, "session_end"),
      ];
      const page = await runPage({ events });
      await choose(page, "P7");
      await expect(page.getByRole("img", { name: /^Timeline: VS Code, 4 events/ })).toBeVisible();
      if (words) await expect(page.getByText(words)).toBeVisible();
      const others = await page.getByText(/clock changed|was closed for|without being timed/).count();
      check(others === (words ? 1 : 0), words ? `time away is explained: ${words.source}` : "a break the participant took is not reported as a problem");
    }),

    // A check that can't be read says so where its answer would be, and Try again really tries again.
    (async () => {
      const page = await open();
      await mock(page);
      let failing = true;
      let audits = 0;
      await page.route(`**/studies/${id}/control-arm-audit**`, (route) => {
        audits += 1;
        return failing ? unavailable(route) : route.fulfill({ json: audit });
      });
      await page.goto(`${base}/studies/${id}?tab=run`);
      const pane = await choose(page, "P1");
      await expect(pane.getByText("The check for AI use couldn’t be loaded.")).toBeVisible();
      check(!/No AI-use signal/.test(await pane.innerText()), "a session that couldn't be checked is never shown as one without a signal");
      const asked = audits;
      await pane.getByRole("button", { name: "Try again" }).click();
      await expect.poll(() => audits).toBe(asked + 1);
      await expect(pane.getByRole("button", { name: "Try again" })).toBeVisible();
      failing = false;
      await pane.getByRole("button", { name: "Try again" }).click();
      await expect(pane).toContainText("No AI-use signal recorded");
      await expect(page.getByRole("button", { name: "3 need a look" })).toBeVisible();
      check(true, "Try again loads the check, and the list marks what it found");
    })(),

    // A session keeps the name its condition had, so after a rename nobody can
    // say that AI was allowed in it.
    (async () => {
      const page = await runPage({ statusDoc: status({ sessions: [...sessions.slice(0, 2), { ...sessions[0], sessionId: "S-P20-1", participantId: "P20", condition: "No assistant" }] }) });
      await expect(await choose(page, "P2")).not.toContainText("AI-use signal");
      const pane = await choose(page, "P20");
      await expect(pane).toContainText("Not checked for AI use: old condition");
      await expect(pane).toContainText("can’t tell whether AI was allowed");
      check(true, "a session under a renamed condition isn't said to allow AI");
    })(),

    // Four different reasons a session can't be checked in full, in words.
    (async () => {
      const gaps = { P1: [{ code: "capture-off", settings: ["clipboard"] }], P3: [{ code: "not-ended" }], P5: [{ code: "not-ended" }], P7: [{ code: "events-missing", events: 3 }, { code: "not-ended" }] };
      const reason = "Capture coverage or complete session boundaries/sequence are missing.";
      const running = { P3: { ended: false, lastReceivedAt: now }, P5: { ended: false }, P7: { ended: false, missingEvents: 3 } };
      const page = await runPage({
        statusDoc: status({ sessions: sessions.slice(0, 12).map((s) => ({ ...s, ...running[s.participantId] })) }),
        auditDoc: { ...audit, sessions: audit.sessions.map((s) => ({
          ...s, ...(gaps[s.participantId] ? { status: "cannot-assess", captureComplete: false, reasons: [reason], captureGaps: gaps[s.participantId] } : { status: "no-evidence" }),
        })) },
      });
      for (const [participant, label, words] of [
        ["P1", "Some capture was off", "Switched off for this link: Pastes. The check for AI use can’t cover it."],
        ["P3", "Still running", "This session is still running. Look again once it has ended."],
        ["P5", "No end recorded", "This session has no recorded end."],
        ["P7", "3 events missing; no end recorded", "3 events never arrived, so signals may be missing too."],
      ]) {
        const pane = await choose(page, participant);
        await expect(pane.getByText(label, { exact: true })).toBeVisible();
        await expect(pane).toContainText(words);
        await expect(pane).not.toContainText("Capture coverage");
      }
      await expect(page.getByRole("button", { name: "3 need a look" })).toBeVisible();
      await expect(cell(page, "P3")).toContainText("running");
      check(true, "a setting switched off, a running session, one with no end and lost events are told apart, and a running one can wait");
    })(),

    // Without a condition marked as working without AI nothing is checked, and every session can still be decided on.
    (async () => {
      const page = await runPage({ protocolDoc: protocol({ controlConditions: [] }) });
      await expect(page.getByRole("button", { name: "2 need a look" })).toBeVisible();
      const pane = await choose(page, "P5");
      check(!/AI/.test((await pane.innerText()).replace(/^.*(without|with) .*$/im, "")), "without a condition that works without AI, nothing is said about AI use");
      await expect(pane.getByRole("combobox", { name: "In the analysis" })).toBeVisible();
      check(true, "and every session can still be included, excluded or marked as a pilot");
    })(),

    (async () => {
      const page = await runPage(undefined, { width: 320, height: 640 });
      const pane = await choose(page, "P5");
      await expect(pane.getByRole("button", { name: "Save decision" })).toBeVisible();
      const wide = await page.evaluate(() => [...document.querySelectorAll("[aria-label='Run'], html")].some((el) => el.scrollWidth > el.clientWidth + 1));
      check(!wide, "a session's pane never scrolls sideways at 320px");
      await shot(page, "session-pane-phone");
    })(),
  ]);
}
