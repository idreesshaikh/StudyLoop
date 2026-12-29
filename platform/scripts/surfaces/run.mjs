/* Run: inviting participants, the list of sessions and what is running. */
import { readFileSync } from "node:fs";

const said = (page) => page.locator("[data-testid=announcer]");
const tokensPath = (id) => `**/studies/${id}/enrollment/tokens`;
const rows = (page) => page.getByRole("list", { name: "Sessions" }).getByRole("button");
/** Open a participant's session, and give its pane. */
const choose = async (page, participant, position = 1) => {
  await rows(page).filter({ hasText: new RegExp(`^${participant} Session ${position}`) }).click();
  return page.getByRole("region", { name: new RegExp(`^${participant} `) });
};
const more = (page) => page.getByRole("button", { name: "More for links" });

/** A link as the server sends it, for mocked lists. */
const row = (participantId, extra = {}) => ({
  id: `t-${participantId}`,
  participantId,
  condition: "Without AI",
  conditionOrder: ["Without AI", "With Copilot"],
  schedule: ["Without AI", "With Copilot"].map((condition) => ({ condition, taskId: "", task: "" })),
  grain: "participant",
  status: "unredeemed",
  connectionString: `http://127.0.0.1:8791#token-${participantId}`,
  captureConfig: { captureConfigVersion: "x", enabledInstruments: [{ name: "stuck", enabled: true }], producerStates: {} },
  captureOverrides: null,
  ...extra,
});

export default async function run({ base, api, post, study, open, check, expect, shot }) {
  const [linked, minting, empty] = await Promise.all([
    study("Run fixture with links", { apply: true }),
    study("Run fixture for creating links", { apply: true }),
    study("Run fixture without links", { apply: true }),
  ]);
  const [p01, p02] = await post(`/studies/${linked}/enrollment/tokens`, { count: 3, grain: "participant" });
  const clipboard = { permissions: ["clipboard-read", "clipboard-write"] };

  await Promise.all([
    // What a link captures is a fact about that link; the study-wide setting says it applies to new links only.
    (async () => {
      const page = await open(`/studies/${linked}?tab=run`);
      const dialog = page.getByRole("dialog", { name: "Capture for new links" });
      const stuck = dialog.getByRole("checkbox", { name: /Questions when stuck/ });
      const turn = async (on) => {
        await more(page).click();
        await page.getByRole("menuitem", { name: "Capture for new links…" }).click();
        await expect(dialog).toContainText("Links that exist keep what they were created with");
        await expect(stuck).toBeChecked({ checked: !on });
        await stuck.setChecked(on);
        await dialog.getByRole("button", { name: "Save" }).click();
        await expect(dialog).toBeHidden();
        await expect(said(page)).toContainText(`Capture for new links updated: Questions when stuck ${on ? "on" : "off"}`);
        await expect(more(page)).toBeFocused();
      };
      await turn(false);
      const links = await api(`/studies/${linked}/enrollment/tokens`);
      const first = links.find((l) => l.id === p01.id);
      check(first.captureConfig.enabledInstruments.some((i) => i.name === "stuck" && i.enabled), "turning a switch off for new links leaves existing links as they were");
      await choose(page, "P01");
      await page.getByRole("button", { name: "More for P01" }).click();
      await page.getByRole("menuitem", { name: "What this link captures" }).click();
      const facts = page.getByRole("dialog", { name: "What P01’s link captures" });
      await expect(facts.getByRole("definition").first()).toHaveText(/^(On|Off|Every)/);
      check(!/true|false/.test(await facts.innerText()), "a link's capture reads On and Off, never true and false");
      await facts.getByRole("button", { name: "Done" }).click();
      await expect(facts).toBeHidden();
      await turn(true);
      const catalog = await api(`/studies/${linked}/enrollment/toggles/catalog`);
      check(catalog.find((e) => e.path.join(".") === "stuck.enabled").currentValue === true, "a capture change for new links can be taken back the same way");
    })(),

    // Copy gives a participant a complete invitation, names them, and says so.
    (async () => {
      const page = await open(`/studies/${linked}?tab=run`, clipboard);
      const pane = await choose(page, "P02");
      await pane.getByRole("button", { name: "Copy invitation for P02" }).click();
      await expect(said(page)).toHaveText("Invitation for P02 copied");
      const text = await page.evaluate(() => navigator.clipboard.readText());
      check(
        text.includes("StudyCode: Connect to Study") && text.includes(p02.connectionString) && text.includes("vscode://") && !text.includes(p01.connectionString),
        "the copied invitation has the install step, P02's own link and the paste fallback",
      );
      await expect(pane.getByText(/only works on this computer/)).toBeVisible();
      check(true, "a link on a local address says it only works on this computer");
      await more(page).click();
      const [download] = await Promise.all([page.waitForEvent("download"), page.getByRole("menuitem", { name: "Download unused links" }).click()]);
      const csv = readFileSync(await download.path(), "utf8");
      check(csv.includes("Participant,Conditions,Link type,VS Code link,Link to paste") && csv.includes(p02.connectionString), "unused links download as a spreadsheet");
    })(),

    // Revoking asks first, names the participant, and keeps focus and the session where they were.
    (async () => {
      const page = await open(`/studies/${linked}?tab=run`);
      const pane = await choose(page, "P03");
      const more = page.getByRole("button", { name: "More for P03" });
      await more.click();
      await page.getByRole("menuitem", { name: "Revoke link…" }).click();
      const dialog = page.getByRole("dialog", { name: "Revoke P03’s link?" });
      await expect(dialog).toContainText("can no longer connect or send data");
      await expect(dialog.getByRole("button", { name: "Cancel" })).toBeFocused();
      await page.keyboard.down("Enter");
      await page.keyboard.up("Enter");
      await expect(dialog).toBeHidden();
      check((await api(`/studies/${linked}/enrollment/tokens`)).find((l) => l.participantId === "P03").status !== "revoked", "a held Enter in the revoke dialog cancels");
      await expect(more).toBeFocused();
      await more.click();
      await page.getByRole("menuitem", { name: "Revoke link…" }).click();
      await dialog.getByRole("button", { name: "Revoke link" }).click();
      await expect(dialog).toBeHidden();
      await expect(said(page)).toHaveText("P03’s link revoked");
      await expect(more).toBeFocused();
      await expect(pane).toContainText("The link is revoked.");
      await expect(rows(page).filter({ hasText: "P03 Session 1" })).toContainText("won’t be recorded");
      check(true, "revoking is confirmed, announced and keeps the focus and the session where they were");
    })(),

    // Creating links: Enter submits, a typed folder is saved, a bad one stops,
    // nothing leaks into the next batch, and closing can't hide the result.
    (async () => {
      const page = await open(`/studies/${minting}?tab=run`, clipboard);
      const posts = [];
      await page.route(tokensPath(minting), async (route) => {
        if (route.request().method() === "POST") {
          posts.push(route.request().postDataJSON());
          await new Promise((done) => setTimeout(done, 800));
        }
        await route.continue();
      });
      const create = page.getByRole("button", { name: "Create participant links" });
      await create.click();
      const dialog = page.getByRole("dialog");
      const folder = dialog.getByRole("textbox", { name: "Study folder" });
      await folder.fill("study-task");
      const count = dialog.getByRole("spinbutton", { name: "How many" });
      await count.fill("2");
      await count.press("Enter");
      await expect(folder).toHaveAttribute("aria-invalid", "true");
      await expect(folder).toBeFocused();
      check(posts.length === 0, "an invalid study folder stops Create with its error beside the field");
      await folder.fill("/home/participant/study-task");
      await expect(folder).not.toHaveAttribute("aria-invalid", "true");
      await count.press("Enter");
      await page.keyboard.press("Escape");
      const title = dialog.getByRole("heading", { name: "2 links created" });
      await expect(title).toBeFocused();
      check(true, "Enter creates links, Escape while creating can't hide the result, and the result takes focus");
      check((await api(`/studies/${minting}/workspace`)).path === "/home/participant/study-task", "the typed study folder is saved as part of Create");
      await expect(dialog.getByRole("button", { name: "Copy all 2 links" })).toBeVisible();
      await dialog.getByRole("button", { name: "Copy invitation for P01" }).click();
      await expect(said(page)).toHaveText("Invitation for P01 copied");
      await dialog.getByRole("button", { name: "Done" }).click();
      await create.click();
      await expect(dialog.getByRole("spinbutton", { name: "How many" })).toHaveValue("1");
      await dialog.getByRole("spinbutton", { name: "How many" }).press("Enter");
      await expect(dialog.getByRole("heading", { name: "1 link created" })).toBeVisible();
      check(posts[0].count === 2 && posts[1].count === 1, "what was chosen for one batch never reaches the next");
      await dialog.getByRole("button", { name: "Done" }).click();
      await expect(rows(page)).toHaveText(["P01", "P02", "P03"].flatMap((p) => [1, 2].map((n) => new RegExp(`^${p} Session ${n}`))));
      check(true, "new links join the list, each participant with their two sessions");
    })(),

    // A failed refresh never closes the dialog or empties the list.
    (async () => {
      const page = await open();
      await page.clock.install();
      await page.goto(`${base}/studies/${linked}?tab=run`);
      await page.getByRole("button", { name: "Create participant links" }).click();
      await page.getByRole("spinbutton", { name: "How many" }).fill("4");
      await page.route(tokensPath(linked), (route) =>
        route.request().method() === "GET" ? route.fulfill({ status: 503, json: { detail: "The server is restarting." } }) : route.continue(),
      );
      await page.clock.runFor(16_000);
      await expect(page.getByRole("dialog")).toBeVisible();
      await expect(page.getByRole("spinbutton", { name: "How many" })).toHaveValue("4");
      await page.keyboard.press("Escape");
      await expect(page.getByText(/Couldn’t be refreshed, last updated/)).toBeVisible();
      await expect(rows(page).first()).toContainText("P01");
      check(true, "a failed refresh keeps the open dialog and the list, and says when it last updated");
    })(),

    // Loading, failed and empty are three different screens.
    (async () => {
      const page = await open();
      let fail = true;
      await page.route(tokensPath(empty), async (route) => {
        if (fail) return route.fulfill({ status: 503, json: { detail: "The server is restarting." } });
        await new Promise((done) => setTimeout(done, 600));
        return route.continue();
      });
      await page.goto(`${base}/studies/${empty}?tab=run`);
      await expect(page.getByRole("alert")).toContainText("The sessions couldn’t be loaded.");
      check(!(await page.getByText("No participants yet").isVisible()), "a failed first load never looks like an empty study");
      fail = false;
      await page.getByRole("button", { name: "Try again" }).click();
      await expect(page.getByRole("heading", { name: "No participants yet" })).toBeVisible();
      check(true, "Try again recovers, and an empty study says how to invite participants");
      await page.reload();
      await expect(page.getByText("Loading sessions…")).toBeVisible();
      check(!(await page.getByText("No participants yet").isVisible()), "while loading, the page says so instead of showing an empty study");
    })(),

    // Whether data arrives is said while a session runs, and a failed check is said as one.
    (async () => {
      const page = await open();
      let now = null;
      const session = () => ({
        sessionId: "s1", participantId: "P01", condition: p01.conditionOrder[0], taskId: "", taskTitle: "", blockIndex: null, blocksTotal: null,
        eventsInWindow: 40, lastEventType: "edit", lastReceivedAt: new Date().toISOString(), lastSeq: 40, rate: [1, 2, 3], missingEvents: 0, ended: false, ...now,
      });
      await page.route(`**/studies/${linked}/live*`, (route) => now
        ? route.fulfill({ json: { now: new Date().toISOString(), windowSeconds: 300, bucketSeconds: 10, sessions: [session()] } })
        : route.fulfill({ status: 503, json: { detail: "Unavailable" } }));
      await page.route(`**/studies/${linked}/status*`, async (route) => {
        const response = await route.fetch();
        const recorded = { ...session(), taskId: "task-a", events: 40, startedAt: new Date().toISOString(), metricRows: 0, sourceCounts: { studycode: 40 }, flaggedEvents: 0, flagKinds: [] };
        await route.fulfill({ response, json: { ...(await response.json()), requiredProducers: [], sessions: [recorded] } });
      });
      await page.goto(`${base}/studies/${linked}?tab=run`);
      await expect(page.getByText("Can’t check for running sessions right now.")).toBeVisible();
      check(true, "a failed live check says so, and never that no session is running");
      now = {};
      await expect(page.getByText("Can’t check for running sessions right now.")).toHaveCount(0, { timeout: 8_000 });
      const pane = page.getByRole("region", { name: /^P01 .*running/ });
      await expect(pane.getByText("Receiving data", { exact: true })).toBeVisible();
      now = { missingEvents: 7 };
      await expect(said(page)).toHaveText("P01: 7 events missing.", { timeout: 8_000 });
      await expect(pane).toContainText("7 events missing");
      await expect(rows(page).first().getByRole("img", { name: "Needs a look" })).toBeVisible();
      check(true, "a running session that starts losing events says so, once, in words");
    })(),

    // A link keeps what it was created with, and lists it.
    (async () => {
      const id = await study("Run fixture, capture changed", { apply: true });
      await post(`/studies/${id}/enrollment/tokens`, { count: 1, grain: "participant" });
      await post(`/studies/${id}/enrollment/toggles`, { instrument: "studycode", path: ["behavior", "captureClipboard"], value: false, rationale: "Synthetic fixture" });
      await post(`/studies/${id}/enrollment/tokens`, { count: 1, grain: "participant" });
      const page = await open(`/studies/${id}?tab=run`);
      const pastes = async (participant) => {
        await choose(page, participant);
        await page.getByRole("button", { name: `More for ${participant}` }).click();
        await page.getByRole("menuitem", { name: "What this link captures" }).click();
        const facts = page.getByRole("dialog", { name: `What ${participant}’s link captures` });
        await expect(facts).toContainText("Every 15 min");
        const value = await facts.locator("dl > div", { hasText: "Pastes" }).getByRole("definition").innerText();
        await facts.getByRole("button", { name: "Done" }).click();
        await expect(facts).toBeHidden();
        return value;
      };
      const values = [await pastes("P01"), await pastes("P02")];
      check(values.join() === "On,Off", `each link lists its own capture (${values.join(", ")})`);
    })(),

    // Progress counts sessions that ended, and moves while the page is open.
    (async () => {
      const id = await study("Run fixture, sessions", { apply: true });
      const [link] = await post(`/studies/${id}/enrollment/tokens`, { count: 1, grain: "participant" });
      const { sessionCredential } = await post("/pair/redeem", { token: link.connectionString.split("#")[1] });
      const headers = { "Content-Type": "application/json", Authorization: `Bearer ${sessionCredential}` };
      const config = await (await fetch(`${base}/studies/${id}/capture-config?sessionId=run-fixture-1`, { headers })).json();
      const send = async (...events) => {
        const body = { source: "studycode", events: events.map(([seq, type]) => ({
          v: 6, ts: new Date().toISOString(), mono: seq * 1000, seq, type, payload: {},
          sessionId: "run-fixture-1", participantId: link.participantId, condition: config.block.condition, taskId: config.block.taskId,
        })) };
        const sent = await fetch(`${base}/ingest/events`, { method: "POST", headers, body: JSON.stringify(body) });
        if (!sent.ok) throw new Error(`ingest -> ${sent.status}`);
      };
      await send([0, "session_start"], [1, "edit_burst"]);
      // The first answer about live sessions waits until the session has ended: its end is counted all the same.
      const early = await open();
      let end;
      const ended = new Promise((resolve) => (end = resolve));
      await early.route("**/live?*", async (route) => { await ended; await route.continue(); });
      await early.goto(`${base}/studies/${id}?tab=run`);
      const page = await open();
      const live = page.waitForResponse("**/live?*"); // the end is only news to a page that saw it run
      await page.goto(`${base}/studies/${id}?tab=run`);
      await live;
      const recorded = (n) => page.getByRole("heading", { name: new RegExp(`^${n} of \\d+ sessions recorded$`) });
      const first = rows(page).filter({ hasText: "P01 Session 1" });
      await expect(first).toContainText("running");
      await expect(recorded(0)).toBeVisible();
      check(true, "a session that has only started runs, and isn't counted as recorded");
      await send([4, "session_end"]); // two events never arrived
      await expect(recorded(1)).toBeVisible();
      await expect(first).not.toContainText("running");
      await expect(first.getByRole("img", { name: "Needs a look" })).toBeVisible();
      await expect(said(page)).toContainText("P01 finished a session.");
      end();
      await expect(early.getByRole("heading", { name: /^1 of \d+ sessions recorded$/ })).toBeVisible();
      check(true, "a finished session counts at once, and its missing events are worth a look");
    })(),

    // Each link is a new participant, so a link per session is offered only
    // where a participant has one session.
    (async () => {
      const single = await study("Run fixture, one session each", { apply: true, fields: { design: "between-subjects", counterbalanced: false } });
      const choose = async (id) => {
        const page = await open(`/studies/${id}?tab=run`);
        await page.getByRole("button", { name: "Create participant links" }).click();
        return page.getByRole("dialog", { name: "Create participant links" });
      };
      const [several, one] = await Promise.all([choose(empty), choose(single)]);
      await expect(several).toContainText("One link per participant, for both their sessions.");
      check((await several.getByRole("radiogroup", { name: "Link type" }).count()) === 0, "a study with two sessions each offers no link per session");
      await one.getByRole("radio", { name: "Per session" }).click();
      await expect(one).toContainText("Another link is always a new participant.");
      check(true, "where a link per session is offered, it says a new link is a new participant");
    })(),

    // Pilots are numbered apart, so the study itself still starts at P01.
    (async () => {
      const id = await study("Run fixture, pilots", { apply: true });
      const page = await open(`/studies/${id}?tab=run`);
      const create = async (count, pilot) => {
        await page.getByRole("button", { name: "Create participant links" }).click();
        const dialog = page.getByRole("dialog");
        await dialog.getByRole("spinbutton", { name: "How many" }).fill(String(count));
        if (pilot) await dialog.getByRole("checkbox", { name: /pilot/ }).check();
        else await expect(dialog.getByRole("checkbox", { name: /pilot/ })).not.toBeChecked();
        await shot(page, `pilot-form-${count}`);
        await dialog.getByRole("button", { name: "Create", exact: true }).click();
        await dialog.getByRole("button", { name: "Done" }).click();
      };
      await create(3, true);
      await create(2, false);
      await expect(page.getByRole("heading", { name: "0 of 48 sessions recorded" })).toBeVisible();
      await expect(rows(page)).toHaveCount(10);
      const listed = await rows(page).allTextContents();
      check(
        ["P01", "P02", "P901", "P902", "P903"].every((p, i) => listed[i * 2].startsWith(p) && listed[i * 2].includes("Pilot") === i > 1),
        "pilots are numbered apart and listed last, and the study starts at P01",
      );
      await shot(page, "pilots");
    })(),

    // A dropout's place in the balanced order goes to a new participant.
    (async () => {
      const id = await study("Run fixture, replacement", { apply: true });
      const links = await post(`/studies/${id}/enrollment/tokens`, { count: 3, grain: "participant" });
      const page = await open(`/studies/${id}?tab=run`);
      await choose(page, "P02");
      const more = page.getByRole("button", { name: "More for P02" });
      await more.click();
      await page.getByRole("menuitem", { name: "Replace participant…" }).click();
      const dialog = page.getByRole("dialog");
      await expect(dialog.getByRole("button", { name: "Cancel" })).toBeFocused();
      await expect(dialog).toContainText("Data already recorded stays in the study.");
      await shot(page, "replace-ask");
      await dialog.getByRole("button", { name: "Replace participant" }).click();
      await expect(dialog.getByRole("button", { name: "Done" })).toBeFocused();
      const now = await api(`/studies/${id}/enrollment/tokens`);
      const added = now.find((link) => !links.some((old) => old.id === link.id));
      await expect(dialog.getByRole("heading")).toHaveText(`${added.participantId} replaces P02`);
      await shot(page, "replace-done");
      check(
        now.length === 4 && now.find((l) => l.participantId === "P02").status === "revoked" && String(added.conditionOrder) === String(links[1].conditionOrder),
        "a replacement gets the dropped participant's conditions in the same order",
      );
      // Not read back: the clipboard is shared with the checks running beside this one.
      await expect(dialog.getByRole("button", { name: `Copy invitation for ${added.participantId}` })).toBeVisible();
      check(true, "the replacement's invitation is offered at once");
      await dialog.getByRole("button", { name: "Done" }).click();
      await expect(more).toBeFocused();
      await more.click();
      await expect(page.getByRole("menuitem", { name: "What this link captures" })).toBeVisible();
      check((await page.getByRole("menuitem", { name: "Replace participant…" }).count()) === 0, "a revoked participant isn't replaced twice");
    })(),

    // With several tasks per condition, each is a session of its own, also when two in a row share the condition.
    (async () => {
      const task = (n) => ({ title: `Task ${n}`, description: `Do task ${n}.` });
      const id = await study("Run fixture, two tasks each", { apply: true, fields: { plannedParticipants: 6, tasksPerCondition: 2, taskEdits: [1, 2, 3, 4].map(task) } });
      const [link] = await post(`/studies/${id}/enrollment/tokens`, { count: 6, grain: "participant" });
      const page = await open(`/studies/${id}?tab=run`);
      await expect(page.getByRole("heading", { name: "0 of 24 sessions recorded" })).toBeVisible();
      await expect(rows(page)).toHaveCount(24);
      const { schedule } = (await api(`/studies/${id}/enrollment/tokens`)).find((row) => row.id === link.id);
      const pane = await choose(page, "P01", 3);
      await expect(pane).toContainText(schedule[2].task);
      check(new Set(schedule.map((one) => one.task)).size === 4, "a participant with four tasks has four sessions, each with its task");
    })(),

    // The list has every session of the participants there are, in the order each meets the conditions.
    (async () => {
      const id = await study("Run fixture, list", { apply: true, fields: { plannedParticipants: 6 } });
      const links = await post(`/studies/${id}/enrollment/tokens`, { count: 5, grain: "participant" });
      const session = (participantId, condition, extra = {}) => ({
        sessionId: `${participantId}-${condition}`, participantId, condition, taskId: "task-a", events: 10, startedAt: "2026-10-05T10:00:00Z",
        ended: true, metricRows: 0, sourceCounts: {}, flaggedEvents: 0, flagKinds: [], missingEvents: 0, lastReceivedAt: null, ...extra,
      });
      const page = await open();
      await page.route(`**/studies/${id}/status*`, async (route) => {
        const response = await route.fetch();
        const [a, b] = [links[0].conditionOrder[0], links[1].conditionOrder[0]];
        await route.fulfill({ response, json: { ...(await response.json()), requiredProducers: [], sessions: [session("P01", a), session("P02", b, { missingEvents: 2, taskTitle: "Fix the parser" })] } });
      });
      await page.goto(`${base}/studies/${id}?tab=run`);
      await expect(page.getByRole("heading", { name: "2 of 12 sessions recorded" })).toBeVisible();
      await expect(rows(page)).toHaveCount(10);
      const shown = (await rows(page).allTextContents()).slice(0, 8).map((text) => /without AI/i.test(text) ? "Without AI" : "With Copilot");
      check(shown.join() === links.slice(0, 4).flatMap((link) => link.conditionOrder).join(), `the list has each participant's order (${shown.slice(0, 4).join(", ")})`);
      const current = page.getByRole("list", { name: "Sessions" }).locator("[aria-current=true]");
      await expect(current).toContainText("P02 Session 1");
      await expect(page.getByRole("region", { name: /^P02 / })).toContainText("2 events missing");
      check(true, "a session with a problem is the one that opens");
      await current.focus();
      await page.keyboard.press("ArrowDown");
      await page.keyboard.press("ArrowDown");
      await expect(current).toBeFocused();
      await expect(current).toContainText("P03 Session 1");
      check((await rows(page).evaluateAll((all) => all.filter((row) => row.tabIndex === 0).length)) === 1, "arrow keys move through the list, and Tab passes it in one step");
      await expect(page.getByRole("button", { name: "Copy invitation for P03" })).toBeVisible();
      await page.getByRole("button", { name: "1 needs a look", exact: true }).click();
      await expect(current).toContainText("P02 Session 1");
      check(true, "a planned session offers its invitation, and what needs a look is one click away");
      const search = page.getByRole("searchbox", { name: "Search sessions" });
      await search.fill("copilot p04");
      await expect(rows(page)).toHaveCount(1);
      await search.fill("parser");
      await expect(rows(page)).toHaveText([/^P02 Session 1/]);
      await search.fill("needs a look");
      await expect(rows(page)).toHaveText([/^P02 Session 1/]);
      await search.fill("p99");
      await expect(page.getByText("No session matches.")).toBeVisible();
      await expect(page.getByRole("region", { name: /^P02 / })).toBeVisible();
      check(true, "each search word matches on its own, and searching never closes the open session");
      await search.fill("");
      await shot(page, "list");
      await page.setViewportSize({ width: 320, height: 640 });
      await page.getByRole("button", { name: "Sessions", exact: true }).click();
      await expect(current).toBeFocused();
      await expect(page.getByRole("region", { name: /^P02 / })).toBeHidden();
      await rows(page).filter({ hasText: "P03 Session 1" }).click();
      await expect(page.getByRole("heading", { name: "P03" })).toBeFocused();
      await expect(rows(page).first()).toBeHidden();
      check(await page.evaluate(() => document.querySelector("[aria-label='Run']").scrollWidth <= innerWidth), "on a phone the list and the session take turns, the focus goes along, and nothing scrolls sideways");
    })(),

    // P2 comes before P10 and P100, however the server sends them.
    (async () => {
      const ids = ["P10", "P2", "P100", "P99"];
      const page = await open();
      await page.route(tokensPath(empty), (route) => route.fulfill({ json: ids.map((id) => row(id)) }));
      await page.goto(`${base}/studies/${empty}?tab=run`);
      await expect(rows(page)).toHaveText(["P2", "P10", "P99", "P100"].flatMap((p) => [1, 2].map((n) => new RegExp(`^${p} Session ${n}`))));
      check(true, "participants sort naturally");
    })(),

    // Until the sessions are here, and when they can't be read, nothing claims
    // that nothing was recorded.
    (async () => {
      const page = await open();
      let fail = true;
      await page.route(`**/studies/${linked}/status*`, async (route) => {
        if (fail) return route.fulfill({ status: 503, json: { detail: "The server is restarting." } });
        await new Promise((done) => setTimeout(done, 700));
        return route.continue();
      });
      await page.goto(`${base}/studies/${linked}?tab=run`);
      await expect(page.getByRole("alert")).toContainText("The sessions couldn’t be loaded.");
      check(!/sessions recorded|not recorded yet/i.test(await page.locator("main").innerText()), "when sessions can't be read, nothing is called unrecorded");
      fail = false;
      await page.getByRole("button", { name: "Try again" }).click();
      await expect(page.getByRole("heading", { name: /^0 of \d+ sessions recorded$/ })).toBeVisible();
      await page.reload();
      await expect(page.getByText("Loading sessions…")).toBeVisible();
      check(!/sessions recorded|not recorded yet/i.test(await page.locator("main").innerText()), "while sessions load, the page says so instead of counting zero");
    })(),
  ]);
}
