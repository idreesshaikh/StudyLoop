// The protocol form keeps every condition of a saved study, checked in the
// built app against a disposable backend. Build the platform first, or point
// --base at an app that is already running on disposable data.
import { spawn } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { parseArgs } from "node:util";
import { chromium, expect } from "@playwright/test";

const ROOT = resolve(import.meta.dirname, "..", "..");
const { values } = parseArgs({ options: { dist: { type: "string" }, screenshots: { type: "string" }, base: { type: "string" }, bundle: { type: "string" } } });
const DIST = resolve(values.dist ?? process.env.UI_DIST ?? join(ROOT, "platform", "dist"));
if (values.screenshots) mkdirSync(values.screenshots, { recursive: true });
if (!values.base && !existsSync(join(DIST, "index.html"))) {
  console.error(`No built app at ${DIST}. Run: npm --prefix platform run build`);
  process.exit(2);
}

const port = await new Promise((ok, fail) => {
  const s = createServer();
  s.listen(0, "127.0.0.1", () => {
    const { port } = s.address();
    s.close(() => ok(port));
  });
  s.on("error", fail);
});
const base = values.base ?? `http://127.0.0.1:${port}`;
const data = mkdtempSync(join(tmpdir(), "manual-protocol-"));
const server = values.base ? null : spawn("uv", ["run", "python", "-c", `
import os
import uvicorn
from middleware.app import create_app
from middleware.settings import Settings
uvicorn.run(create_app(Settings()), host="127.0.0.1", port=int(os.environ["MIDDLEWARE_PORT"]))
`], {
  cwd: ROOT,
  env: {
    ...process.env,
    DATABASE_URL: "",
    MIDDLEWARE_AUTH: "none",
    MIDDLEWARE_TOKEN: "",
    MIDDLEWARE_PROTOCOL: "",
    MIDDLEWARE_PORT: String(port),
    MIDDLEWARE_WEB: DIST,
    MIDDLEWARE_DB: join(data, "ui.sqlite3"),
    MIDDLEWARE_DATA_DIR: data,
    MIDDLEWARE_LITERATURE: "0",
    MIDDLEWARE_SETTINGS: "",
    LLM_API_KEY: "",
    LLM_BASE_URL: "",
  },
  detached: process.platform !== "win32",
  stdio: "ignore",
});
const closed = server ? new Promise((ok) => server.once("close", ok)) : Promise.resolve();
const stop = (signal = "SIGTERM") => {
  if (!server) return;
  try {
    if (server.pid && process.platform !== "win32") process.kill(-server.pid, signal);
    else server.kill(signal);
  } catch (error) { if (error.code !== "ESRCH") throw error; }
};
const onExit = () => stop();
process.on("exit", onExit);

const failures = [];
const check = (ok, message) => {
  console.log(`${ok ? "PASS" : "FAIL"}: ${message}`);
  if (!ok) failures.push(message);
};
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const api = async (path, body) => {
  const res = await fetch(base + path, body && {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  if (!res.ok) throw new Error(`${path} -> ${res.status} ${await res.text()}`);
  return res.json();
};

const NAMES = ["Control", "Chat only", "Inline only", "Chat and inline", "Agent", "Agent with chat"];
const study = async (conditions, tasks = ["first", "second", "third"]) => {
  const { id } = await api("/studies", { name: `${conditions.length} conditions` });
  await api(`/studies/${id}/quick-protocol`, {
    title: `Assistance with ${conditions.length} conditions`,
    researchQuestions: ["Does the form of AI assistance change debugging time?"],
    design: "within-subjects",
    conditions,
    participantDescription: "Python developers",
    plannedParticipants: 24,
    taskDescription: "Fix the first seeded bug.",
    taskEdits: tasks.map((n) => ({ description: `Fix the ${n} seeded bug.`, minutes: 5 })),
    sessionMinutes: 60,
    measures: ["Time to first passing test"],
    measureIds: ["E1"],
    typedMeasures: true,
    counterbalanced: true,
  });
  return id;
};

let browser;
try {
  for (let i = 0; ; i++) {
    try { await api("/health"); break; } catch {
      if (i > 60) throw new Error("backend did not start");
      await new Promise((r) => setTimeout(r, 500));
    }
  }
  browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 1280, height: 800 } });
  const page = await context.newPage();
  page.on("pageerror", (error) => check(false, `uncaught browser error: ${error.message}`));
  /** Whether the open menu offers exactly these; waits for it to open and for the one before to close. */
const options = (names) => expect(page.getByRole("option")).toHaveText(names).then(() => true, () => false);
const dialog = page.getByRole("dialog", { name: "Protocol details" });
  const fields = dialog.getByRole("textbox", { name: /^Condition( \d+)?$/ });
  const shown = () => fields.evaluateAll((inputs) => inputs.map((input) => input.value));
  const edit = async () => {
    await page.waitForLoadState("networkidle");
    await page.getByRole("button", { name: "Edit details", exact: true }).click();
    await expect(dialog.getByRole("textbox", { name: "Study name" })).toBeVisible();
  };
  const save = async (id) => {
    const response = page.waitForResponse((r) => r.url().endsWith(`/studies/${id}/quick-protocol`));
    await dialog.getByRole("button", { name: "Save draft", exact: true }).click();
    const saved = await response;
    if (saved.ok()) {
      await dialog.waitFor({ state: "hidden" });
      // Saving leads to the review; close it to return to the draft.
      const review = page.getByRole("dialog", { name: "Review protocol" });
      if (await review.waitFor({ timeout: 3000 }).then(() => true, () => false)) {
        await review.getByRole("button", { name: "Close", exact: true }).click();
        await review.waitFor({ state: "hidden" });
      }
    }
    return { sent: saved.request().postDataJSON().conditions, saved: (await saved.json()).protocol?.conditions };
  };

  for (const count of [2, 3, 4, 6]) {
    const names = NAMES.slice(0, count);
    const id = await study(names);
    await page.goto(`${base}/studies/${id}?tab=protocol`);
    await edit();
    check(same(await shown(), names), `${count} conditions: the form shows each one in order`);
    await expect(dialog.getByText(`Each participant does ${count > 2 ? "every condition" : "both conditions"}.`, { exact: true })).toBeVisible();
    await expect(dialog.getByText(`Each participant’s tasks take up to ${count * 5} of the 60 minutes.`)).toBeVisible();
    for (const width of [1280, 390, 320]) {
      await page.setViewportSize({ width, height: 800 });
      await fields.first().scrollIntoViewIfNeeded();
      const layout = await fields.evaluateAll((inputs) => {
        const boxes = inputs.map((input) => input.closest(".field").getBoundingClientRect());
        const body = inputs[0].closest('[role="region"]');
        return {
          columns: new Set(boxes.map((box) => Math.round(box.left))).size,
          overlap: boxes.some((a, i) => boxes.some((b, j) => i < j && a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom)),
          overflow: body.scrollWidth > body.clientWidth,
        };
      });
      check(!layout.overlap && !layout.overflow && layout.columns === (width > 640 ? 2 : 1), `${count} conditions, ${width}px: fields stay in ${width > 640 ? "two columns" : "one column"} without overlap or overflow`);
      if (values.screenshots) await page.screenshot({ path: join(values.screenshots, `conditions-${count}-${width}.png`) });
    }
    await page.setViewportSize({ width: 1280, height: 800 });
    const unchanged = await save(id);
    check(same(unchanged.sent, names) && same(unchanged.saved, names), `${count} conditions: saving without a change keeps every one`);

    const renamed = names.with(-1, "Renamed condition");
    await edit();
    await fields.last().fill("");
    await dialog.getByRole("button", { name: "Save draft", exact: true }).click();
    await expect(fields.last()).toHaveAttribute("aria-invalid", "true");
    await fields.last().fill(renamed.at(-1));
    const edited = await save(id);
    check(same(edited.sent, renamed) && same(edited.saved, renamed), `${count} conditions: the last one can be edited and the rest stay`);
    await edit();
    check(same(await shown(), renamed), `${count} conditions: reopening shows the saved names`);
  }

  // Two tasks per condition: the time, the saved protocol, the review and each link's order all follow it.
  const repeated = await study(["Control", "Chat"], ["first", "second", "third", "fourth"]);
  await page.goto(`${base}/studies/${repeated}?tab=protocol`);
  await edit();
  const perCondition = dialog.getByRole("combobox", { name: "Tasks per condition" });
  await expect(perCondition).toHaveText("1 task");
  await perCondition.click();
  check(await options(["1 task", "2 tasks"]), "four tasks over two conditions: one or two tasks per condition");
  await page.getByRole("option", { name: "2 tasks" }).click();
  await expect(dialog.getByText("Each participant’s tasks take up to 20 of the 60 minutes.")).toBeVisible();
  if (values.screenshots) await page.screenshot({ path: join(values.screenshots, "tasks-per-condition.png") });
  // Eye tracking brings the screen video, which can't then be left out.
  const recorder = (name) => dialog.getByRole("group", { name: "What is recorded" }).getByRole("checkbox", { name });
  await recorder("Eye tracking").click();
  await expect(recorder("Screen")).toBeChecked();
  await expect(recorder("Screen")).toBeDisabled();
  // A measure brings every recorder it is computed from.
  const measure = (name) => dialog.getByRole("group", { name: /^Measures/ }).getByRole("checkbox", { name });
  await measure("Fixation duration").click();
  await measure("Gaze on code").click();
  await expect(recorder("JetBrains IDE")).toBeChecked();
  await expect(recorder("JetBrains IDE")).toBeDisabled();
  await expect(recorder("Eye tracking")).toBeDisabled();
  if (values.screenshots) {
    for (const width of [1280, 390]) {
      await page.setViewportSize({ width, height: 800 });
      await measure("Gaze on code").scrollIntoViewIfNeeded();
      await page.waitForTimeout(400);
      await page.screenshot({ path: join(values.screenshots, `gaze-measures-${width}.png`) });
      await recorder("Eye tracking").scrollIntoViewIfNeeded();
      await page.waitForTimeout(400); // the tick fades in
      await page.screenshot({ path: join(values.screenshots, `recorders-${width}.png`) });
    }
    await page.setViewportSize({ width: 1280, height: 800 });
  }
  await save(repeated);
  const draft = await api(`/studies/${repeated}/conversation/compile`, {});
  check(draft.protocol?.participants?.tasksPerCondition === 2 && draft.protocol.protocolVersion === 7, "two tasks per condition are saved in the draft");
  await edit();
  await expect(perCondition).toHaveText("2 tasks");
  await expect(recorder("Eye tracking")).toBeChecked();
  check(same(draft.protocol.instruments.recorders, ["gaze", "intellij"]), "the recorders the gaze measures need are saved with the study");
  check(true, "reopening shows two tasks per condition");
  await dialog.getByRole("button", { name: "Cancel", exact: true }).click();
  await api(`/studies/${repeated}/conversation/approve`, { compilationId: draft.compilationId });
  const links = await api(`/studies/${repeated}/enrollment/tokens`, { count: 8, grain: "participant" });
  check(links.every((link) => new Set(link.conditionOrder).size === 2) && new Set(links.map((link) => link.condition)).size === 2, "participants meet both conditions, and half start with each");
  if (values.bundle) writeFileSync(values.bundle, Buffer.from(await (await fetch(`${base}/studies/${repeated}/data-bundle`)).arrayBuffer()));
  if (values.bundle) writeFileSync(`${values.bundle}.links.json`, JSON.stringify(links.map(({ participantId, conditionOrder }) => ({ participantId, conditionOrder }))));

  // The sessions StudyGaze exported, one file each, become results: added once, charted and checked.
  const session = (link, condition, n, more, studyId = repeated, tasks = draft.protocol.tasks) => ({
    name: `${link.participantId}-S0${n + 1}-participant.json`,
    mimeType: "application/json",
    buffer: Buffer.from(JSON.stringify({
      studyId,
      rows: [{
        schemaVersion: 6, source: "metrics", type: "session", ts: `2026-01-0${n + 1}T10:45:00Z`, seq: null, flags: [],
        sessionId: `${link.participantId}-S0${n + 1}`, participantId: link.participantId, condition, taskId: tasks[n].id,
        payload: { durationMinutes: 45, fixationMedianMs: 210 + 7 * link.participantId.at(-1) + (condition === "Chat" ? 18 : 0), codeLineFixationPct: 60 - (condition === "Chat" ? 12 : 0), gazeLossPct: 4, maxDataLossPct: 20, ...more },
      }],
    })),
  });
  const files = links.flatMap((link) => [...new Set(link.conditionOrder)].map((condition, n) => session(link, condition, n)));
  await page.goto(`${base}/studies/${repeated}?tab=run`);
  await page.getByLabel("Recording files").setInputFiles(files);
  const imported = page.getByRole("dialog", { name: "16 files imported" });
  await expect(imported).toBeVisible();
  await imported.getByRole("button", { name: "Done" }).click();
  await expect(imported).toHaveCount(0);
  const { sessions: stored } = await api(`/studies/${repeated}/status`);
  check(stored.length === 16 && stored.every((s) => s.ended && s.recorder === "studygaze"), "sixteen StudyGaze exports are added in one go");
  await expect(page.getByText("Nothing needs a look", { exact: true })).toBeVisible();
  await page.getByRole("list", { name: "Sessions" }).getByRole("button", { name: /^P0?1 Session 1/ }).click();
  await expect(page.getByRole("region", { name: /^P0?1 / }).getByRole("heading", { name: /^Timeline/ })).toBeVisible();
  check(true, "a StudyGaze session is not reported as missing StudyCode’s data");
  const again = async (file, said) => {
    await page.getByLabel("Recording files").setInputFiles(file);
    await expect(page.getByRole("dialog")).toContainText(said);
    await page.keyboard.press("Escape");
    await expect(page.getByRole("dialog")).toHaveCount(0);
  };
  await again(files[0], "1 session already here.");
  // An exclusion made in StudyGaze shows as the decision, with its reason, and goes when StudyGaze counts the session again.
  const decision = page.getByRole("form", { name: /^Decision for P0?1/ });
  await again(session(links[0], links[0].conditionOrder[0], 0, { excluded: "too much gaze lost" }), "1 session updated");
  await expect(decision).toContainText("Excluded in StudyGaze: too much gaze lost.");
  await expect(decision.getByRole("combobox", { name: "In the analysis" })).toHaveText("Exclude");
  await expect(page.getByText("1 excluded", { exact: true })).toBeVisible();
  if (values.screenshots) await page.screenshot({ path: join(values.screenshots, "gaze-excluded.png") });
  await again(files[0], "1 session updated");
  await expect(decision.getByRole("combobox", { name: "In the analysis" })).toHaveText("Undecided");
  check(true, "an exclusion made in StudyGaze is the session’s decision until StudyGaze counts it again");
  await page.getByRole("button", { name: "Data", exact: true }).click();
  await page.getByRole("combobox", { name: "Measure" }).click();
  await page.getByRole("option", { name: /^Gaze on code/ }).click();
  await expect(page.getByText("Share of a session’s fixations that landed on a line of code.")).toBeVisible();
  check(true, "a gaze measure is charted by condition");
  const { outcomes } = await api(`/studies/${repeated}/outcome-checks`);
  const gaze = outcomes.filter((o) => o.producer === "studygaze" && o.status === "observed" && o.pairedParticipants === 8);
  check(gaze.length === 2, "the measure check finds both gaze measures for all eight participants");
  if (values.screenshots) {
    for (const width of [1280, 390]) {
      await page.setViewportSize({ width, height: 900 });
      await page.waitForTimeout(400);
      await page.screenshot({ path: join(values.screenshots, `gaze-data-${width}.png`), fullPage: true });
      await page.getByRole("heading", { name: "Measurements" }).scrollIntoViewIfNeeded();
      await page.getByRole("combobox", { name: "Measure" }).evaluate((el) => el.scrollIntoView({ block: "start" }));
      await page.screenshot({ path: join(values.screenshots, `gaze-chart-${width}.png`) });
    }
    await page.setViewportSize({ width: 1280, height: 800 });
    writeFileSync(join(values.screenshots, "outcomes.json"), JSON.stringify(outcomes, null, 1));
    writeFileSync(join(values.screenshots, "dataset.json"), JSON.stringify(await api(`/studies/${repeated}/dataset`)));
    writeFileSync(join(values.screenshots, "protocol.json"), JSON.stringify(draft.protocol));
  }

  // A study recorded only with StudyGaze: no StudyCode in the protocol, and Run asks nobody to install it.
  const gazeOnly = await study(["Control", "Chat"], ["first", "second"]);
  await page.goto(`${base}/studies/${gazeOnly}?tab=protocol`);
  await edit();
  await expect(recorder("StudyCode in VS Code")).toBeDisabled();
  for (const ticked of await dialog.getByRole("group", { name: /^Measures/ }).getByRole("checkbox", { checked: true }).all()) await ticked.click();
  await expect(recorder("StudyCode in VS Code")).toBeEnabled();
  await recorder("StudyCode in VS Code").click();
  await recorder("Eye tracking").click();
  await measure("Fixation duration").click();
  // What was used stays in the form; a measure that StudyCode records would bring it back.
  await expect(measure("Time to first passing test")).not.toBeChecked();
  await expect(measure("Workload (raw NASA-TLX)")).toBeVisible();
  await expect(measure("Self-rated code understanding")).toBeVisible();
  await expect(recorder("StudyCode in VS Code")).not.toBeChecked();
  check(true, "a study StudyGaze records can ask questionnaires without StudyCode");
  const shoot = async (name) => {
    if (!values.screenshots) return;
    for (const width of [1280, 390]) {
      await page.setViewportSize({ width, height: 800 });
      await page.waitForTimeout(400);
      await page.screenshot({ path: join(values.screenshots, `${name}-${width}.png`) });
    }
    await page.setViewportSize({ width: 1280, height: 800 });
  };
  for (const width of values.screenshots ? [1280, 390] : []) {
    await page.setViewportSize({ width, height: 800 });
    await recorder("StudyCode in VS Code").evaluate((el) => el.scrollIntoView({ block: "center" }));
    await page.waitForTimeout(400);
    await page.screenshot({ path: join(values.screenshots, `gaze-only-form-${width}.png`) });
  }
  await page.setViewportSize({ width: 1280, height: 800 });
  await save(gazeOnly);
  const bare = await api(`/studies/${gazeOnly}/conversation/compile`, {});
  check(bare.valid && same(bare.protocol.instruments, { recorders: ["gaze"] }), "a study can leave StudyCode out");
  await edit();
  await expect(recorder("StudyCode in VS Code")).not.toBeChecked();
  await dialog.getByRole("button", { name: "Cancel", exact: true }).click();
  await api(`/studies/${gazeOnly}/conversation/approve`, { compilationId: bare.compilationId });
  // Everyone does every condition, so their number decides their order: nobody is added by hand.
  const saves = async (button) => (await Promise.all([page.waitForEvent("download"), button.click()]))[0].suggestedFilename();
  await page.goto(`${base}/studies/${gazeOnly}?tab=run`);
  const planned = page.getByRole("list", { name: "Sessions", exact: true }).getByRole("button");
  await expect(planned.nth(0)).toHaveText(/^P01 Session 1Control, not recorded yet$/);
  await expect(planned.nth(2)).toHaveText(/^P02 Session 1Chat, not recorded yet$/);
  await expect(page.getByRole("heading", { name: `0 of ${await planned.count()} sessions recorded` })).toBeVisible();
  check(true, "who starts with which condition is there before anyone is recorded");
  await shoot("gaze-only-empty");
  check((await page.getByRole("button", { name: "Add participants" }).count()) === 0 && (await saves(page.getByRole("button", { name: "Download study file" }))) === "assistance-with-2-conditions-study.yaml", "a study StudyGaze records starts with its study file, not with a list of participants");
  // StudyLoop's own app says when StudyGaze is installed beside it: the study then goes there by itself, and its sessions come back.
  const beside = await browser.newPage({ userAgent: "StudyLoop StudyGaze", viewport: { width: 1280, height: 800 } });
  await beside.goto(`${base}/studies/${gazeOnly}?tab=run`);
  const devtools = await beside.context().newCDPSession(beside);
  await devtools.send("Page.enable");
  const handed = new Promise((ok) => devtools.on("Page.frameRequestedNavigation", ({ url }) => ok(new URL(url).searchParams.get("from"))));
  await beside.getByRole("button", { name: "Record in StudyGaze" }).click();
  check((await handed) === `${base}/studies/${gazeOnly}` && (await beside.getByRole("button", { name: "Download study file" }).count()) === 0, "with StudyGaze installed, the app hands the study over");
  check((await fetch(`${await handed}/study-file`)).headers.get("content-type").includes("yaml"), "the address it hands over gives the study’s file");
  if (values.screenshots) await beside.screenshot({ path: join(values.screenshots, "gaze-only-handover.png") });
  const place = await page.getByRole("button", { name: "Import recordings…" }).boundingBox();
  await page.getByLabel("Recording files").setInputFiles(["P01", "P02"].map((participantId, i) => session({ participantId }, ["Control", "Chat"][i], 0, {}, gazeOnly, bare.protocol.tasks)));
  await page.getByRole("dialog", { name: "2 files imported" }).getByRole("button", { name: "Done" }).click();
  await expect(page.getByRole("heading", { name: `2 of ${await planned.count()} sessions recorded` })).toBeVisible();
  const joined = await api(`/studies/${gazeOnly}/enrollment/tokens`);
  check(same(joined.map((p) => [p.participantId, p.conditionOrder[0]]), [["P01", "Control"], ["P02", "Chat"]]) && same(await page.getByRole("button", { name: "Import recordings…" }).boundingBox(), place), "the import brings its participants along, and its button stays where it was");

  await beside.evaluate(() => dispatchEvent(new Event("focus")));
  await expect(beside.getByRole("heading", { name: /^2 of \d+ sessions recorded$/ })).toBeVisible();
  await expect(beside.getByRole("button", { name: "Record in StudyGaze" })).toBeVisible();
  check(true, "sessions sent from StudyGaze are there when its window is left");
  if (values.screenshots) await beside.screenshot({ path: join(values.screenshots, "gaze-only-handover-list.png") });
  await beside.close();

  // One condition each: StudyGaze gives it out, so nobody is added by hand here either.
  const { id: one } = await api("/studies", { name: "One each", protocol: { ...bare.protocol, participants: { ...bare.protocol.participants, design: "between-subjects" } } });
  await api(`/studies/${one}/conversation/approve`, { compilationId: (await api(`/studies/${one}/conversation/compile`, {})).compilationId });
  await page.goto(`${base}/studies/${one}?tab=run`);
  await expect(planned.nth(0)).toHaveText(/^P01( Session 1)?Not recorded yet$/);
  await page.getByLabel("Recording files").setInputFiles(["P01", "P02"].map((participantId, i) => session({ participantId }, ["Chat", "Control"][i], 0, {}, one, bare.protocol.tasks)));
  await page.getByRole("dialog", { name: "2 files imported" }).getByRole("button", { name: "Done" }).click();
  await expect(page.getByRole("heading", { name: /^2 of \d+ sessions recorded$/ })).toBeVisible();
  await shoot("gaze-only-list");
  const theirs = await api(`/studies/${one}/enrollment/tokens`);
  check(same(theirs.map((p) => [p.participantId, p.condition]), [["P01", "Chat"], ["P02", "Control"]]), "the import takes over the condition StudyGaze gave each participant");
  const panel = await page.getByRole("main").innerText();
  check(!/VS Code|StudyCode|invitation|\blinks?\b/i.test(panel), `Run asks for no StudyCode in a study without it${panel.match(/.*(VS Code|StudyCode|invitation|\blinks?\b).*/i)?.[0] ?? ""}`);

  await page.goto(`${base}/studies/${gazeOnly}?tab=run`);
  const gazeSessions = page.getByRole("list", { name: "Sessions", exact: true }).getByRole("button");
  const leaving = page.getByRole("dialog");

  // Someone who won't come back.
  const before = Number((await page.getByRole("heading", { name: /sessions recorded$/ }).innerText()).match(/of (\d+)/)[1]);
  await gazeSessions.filter({ hasText: "P01" }).first().click();
  await page.getByRole("button", { name: "More for P01" }).click();
  await page.getByRole("menuitem", { name: "Mark as dropped out…" }).click();
  check(!/VS Code|StudyCode|invitation|\blinks?\b/i.test(await leaving.innerText()), "marking a dropout mentions no link in a study without StudyCode");
  await leaving.getByRole("button", { name: "Mark as dropped out" }).click();
  await expect(gazeSessions.filter({ hasText: "P01 Session 2" })).toContainText("won’t be recorded", { ignoreCase: true });
  await page.getByRole("button", { name: "More for P01" }).click();
  check(before > 0 && same(await page.getByRole("menuitem").allInnerTexts(), ["Delete all data…"]), "a dropout is waited for no longer, and only what they recorded is left to delete");
  await page.keyboard.press("Escape");
  await shoot("gaze-only-dropout");

  // An observation study: No comparison leaves one condition, and choosing a comparison again brings the others back.
  const watched = await study(["Control", "Chat"], ["first", "second"]);
  await page.goto(`${base}/studies/${watched}?tab=protocol`);
  await edit();
  const design = dialog.getByRole("combobox", { name: "Study design" });
  const choose = async (name) => {
    await design.click();
    await page.getByRole("option", { name: new RegExp(`^${name}`) }).click();
  };
  await choose("No comparison");
  check(same(await shown(), ["Control"]), "no comparison leaves one condition");
  await choose("Between-subjects");
  check(same(await shown(), ["Control", "Chat"]), "choosing a comparison again brings the other conditions back");
  await choose("No comparison");
  await fields.first().fill("Everyone");
  await expect(dialog.getByText("Each participant does every task.")).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Add condition" })).toHaveCount(0);
  await dialog.getByRole("spinbutton", { name: "Planned participants" }).fill("10");
  await dialog.getByRole("textbox", { name: "Ethics approval" }).fill("EK-2026-14");
  check((await dialog.getByRole("textbox", { name: /^How they differ/ }).count()) === 0, "one condition isn’t asked how it differs");
  await fields.first().evaluate((el) => el.scrollIntoView({ block: "center" }));
  await shoot("one-condition-form");
  await save(watched);
  await expect(page.getByText(/^No comparison/).first()).toBeVisible();
  const observed = await api(`/studies/${watched}/conversation/compile`, {});
  check(observed.valid && same(observed.protocol.conditions, ["Everyone"]) && observed.protocol.participants.planned === 10, "an observation study is a valid protocol");
  check(observed.protocol.study.ethicsRef === "EK-2026-14", "the ethics approval is part of the protocol");
  await edit();
  await expect(design).toHaveText("No comparison");
  await dialog.getByRole("button", { name: "Cancel", exact: true }).click();
  await api(`/studies/${watched}/conversation/approve`, { compilationId: observed.compilationId });
  await page.goto(`${base}/studies/${watched}?tab=plan`);
  await expect(page.getByText("is 19% to 81%.", { exact: false })).toBeVisible();
  check(true, "Plan says how precisely ten participants describe a pass rate");
  await shoot("one-condition-plan");

  // Novices and experts: nobody is assigned, so whoever adds participants says which group they are in.
  const grouped = await study(["Novices", "Experts"], ["first", "second"]);
  await page.goto(`${base}/studies/${grouped}?tab=protocol`);
  await edit();
  await choose("Existing groups");
  await expect(dialog.getByText("If they also try two versions, choose Two factors.")).toBeVisible();
  await design.evaluate((el) => el.scrollIntoView({ block: "center" }));
  await shoot("groups-form");
  await save(grouped);
  await expect(page.getByText(/^Existing groups/).first()).toBeVisible();
  await edit();
  await expect(design).toHaveText("Existing groups");
  await dialog.getByRole("button", { name: "Cancel", exact: true }).click();
  const asGroups = await api(`/studies/${grouped}/conversation/compile`, {});
  check(asGroups.valid && asGroups.protocol.participants.groups === true, "a study can compare groups people belong to already");
  await api(`/studies/${grouped}/conversation/approve`, { compilationId: asGroups.compilationId });
  await page.goto(`${base}/studies/${grouped}?tab=run`);
  await page.getByRole("button", { name: "Create participant links" }).click();
  const joining = page.getByRole("dialog");
  await joining.getByRole("spinbutton", { name: "How many" }).fill("3");
  await page.waitForTimeout(400); // the dialog has opened
  const pilots = await joining.getByRole("checkbox", { name: "These are pilots" }).boundingBox();
  await joining.getByRole("button", { name: "Create", exact: true }).click();
  await expect(joining.getByText("Choose their group.")).toBeVisible();
  const still = await joining.getByRole("checkbox", { name: "These are pilots" }).boundingBox();
  check(same(still, pilots), `a missing group is asked for and nothing moves (${still.y - pilots.y} px)`);
  await shoot("groups-missing");
  await joining.getByRole("combobox", { name: "Group" }).click();
  await page.getByRole("option", { name: "Experts" }).click();
  await shoot("groups-add");
  await joining.getByRole("button", { name: "Create", exact: true }).click();
  await expect(joining.getByRole("list", { name: "New links" }).getByRole("listitem")).toHaveCount(3);
  await joining.getByRole("button", { name: "Done" }).click();
  check((await api(`/studies/${grouped}/enrollment/tokens`)).every((link) => link.condition === "Experts"), "participants get the group they belong to, never one that is drawn");

  // Each group does both versions: the second of two factors is who somebody is.
  const mixed = await study(["Usual tool", "New tool"], ["first", "second"]);
  await page.goto(`${base}/studies/${mixed}?tab=protocol`);
  await edit();
  await choose("Two factors");
  const second = dialog.getByRole("combobox", { name: "Design of the second factor" });
  const level = (name) => dialog.getByRole("textbox", { name });
  await expect(second).toHaveText("Within-subjects");
  await second.evaluate((el) => el.scrollIntoView({ block: "center" }));
  const placed = await second.boundingBox();
  await second.click();
  await page.getByRole("option", { name: "Existing groups" }).filter({ hasText: "Nobody is assigned" }).click();
  await expect(level("Second factor, level 1")).toHaveAttribute("placeholder", "e.g. Novices");
  check(same(await second.boundingBox(), placed), "choosing who meets the second factor moves nothing");
  await level("Second factor, level 1").fill("Novices");
  await level("Second factor, level 2").fill("Experts");
  const main = dialog.getByRole("combobox", { name: "Main question" });
  await expect(main).toHaveText("Whether one group changes more");
  await main.click();
  check(
    await options(["Whether one group changes more", "Usual tool against New tool", "All three alike"]),
    "the conclusion can rest on one of the answers two factors give",
  );
  await page.keyboard.press("Escape");
  await shoot("two-groups-form");
  // The main measure is the one it was, whatever is chosen beside it.
  const results = dialog.getByRole("textbox", { name: "Results you enter" });
  const mainMeasure = dialog.getByRole("combobox", { name: "Main measure" });
  await results.fill("Score (out of 20)");
  await measure("Time to first passing test").uncheck();
  await measure("Time on task").check();
  await expect(mainMeasure).toHaveText("Score (out of 20)");
  await results.fill("Points (out of 20)");
  await expect(mainMeasure).toHaveText("Points (out of 20)");
  await results.fill("");
  // An area needs the eye tracker, and is chosen like any other measure.
  const areas = dialog.getByRole("textbox", { name: "Areas you draw" });
  const tracker = dialog.getByRole("checkbox", { name: "Eye tracking" });
  await expect(tracker).not.toBeChecked();
  check(await areas.count() === 0, "areas to look at are asked about once the study records where people look");
  await tracker.check();
  await areas.fill("Price tag\nWarning sign?");
  await expect(tracker).toBeDisabled();
  await mainMeasure.click();
  check(
    await options(["Time on task", "Share of gaze on Price tag", "Warning sign looked at?"]),
    "areas are measures, by how much people look at them or whether they do",
  );
  await page.keyboard.press("Escape");
  await areas.fill("");
  await tracker.uncheck();
  await expect(areas).toBeVisible();
  await measure("Time to first passing test").check();
  await measure("Time on task").uncheck();
  // Another design and back again: nothing is lost.
  await choose("Between-subjects");
  await expect(level("Condition 2")).toHaveValue("New tool");
  await choose("Two factors");
  await expect(second).toHaveText("Existing groups");
  await expect(level("Second factor, level 2")).toHaveValue("Experts");
  await save(mixed);
  await expect(page.getByText("Two factors: each participant does Usual tool and New tool, in a balanced order, and belongs to one group already: Novices or Experts")).toBeVisible();
  const both = await api(`/studies/${mixed}/conversation/compile`, {});
  check(both.protocol.mainAnswer === "interaction", "the plan says which answer the conclusion rests on");
  check(both.valid && both.protocol.participants.secondFactor === "between-subjects" && both.protocol.participants.groups === true, "each of two groups can do both versions");
  await edit();
  await expect(second).toHaveText("Existing groups");
  await dialog.getByRole("button", { name: "Cancel", exact: true }).click();
  await api(`/studies/${mixed}/conversation/approve`, { compilationId: both.compilationId });
  await page.goto(`${base}/studies/${mixed}?tab=plan`);
  await page.getByRole("textbox", { name: "Effect to detect" }).or(page.getByRole("spinbutton", { name: "Effect to detect" })).fill("3");
  await page.getByRole("spinbutton", { name: "SD of differences" }).fill("5");
  await page.getByRole("button", { name: "Calculate and save plan" }).click();
  const enough = (what) => expect(page.getByText(`Enough to show ${what}`, { exact: false })).toBeVisible();
  const recruit = async () => Number((await page.getByRole("heading", { name: /^Recruit \d+ participants/ }).innerText()).match(/\d+/)[0]);
  // The question is whether the tool helps one group more, which takes more people than whether it helps.
  await enough("whether one group changes more.");
  const forGroups = await recruit();
  const question = page.getByRole("combobox", { name: "What to show" });
  const asked = await question.boundingBox();
  await question.click();
  await page.getByRole("option", { name: "Usual tool against New tool" }).click();
  await expect(page.getByText("The question changed since this plan was calculated.")).toBeVisible();
  check(same(await question.boundingBox(), asked), "another question for the plan moves nothing");
  await page.getByRole("button", { name: "Calculate and save plan" }).click();
  await enough("the difference the first factor makes, not whether one group changes more.");
  check(forGroups > 2 * (await recruit()), "that one group gains more takes many more people to show");
  await shoot("two-groups-plan");
  await page.goto(`${base}/studies/${mixed}?tab=run`);
  await page.getByRole("button", { name: "Create participant links" }).click();
  await page.getByRole("dialog").getByRole("combobox", { name: "Group" }).click();
  check(await options(["Novices", "Experts"]), "whoever adds participants names their group, not a condition");

  const { id: empty } = await api("/studies", { name: "No protocol" });
  await page.goto(`${base}/studies/${empty}?tab=protocol`);
  await page.getByRole("button", { name: /^(Edit details|Enter protocol details)$/ }).first().click();
  await expect(fields.first()).toBeVisible();
  check(same(await shown(), ["", ""]), "a new study still starts with two empty conditions");
  await fields.first().fill("Paper");
  await expect.poll(() => page.evaluate((key) => localStorage.getItem(key), `studyloop:protocol-form:${empty}`)).toContain("Paper");
  await page.close();
  const later = await context.newPage();
  await later.goto(`${base}/studies/${empty}?tab=protocol`);
  await later.getByRole("button", { name: "Enter protocol details" }).first().click();
  await expect(later.getByText("Restored the changes you hadn’t saved.")).toBeVisible();
  check((await later.getByRole("textbox", { name: "Condition 1" }).inputValue()) === "Paper", "a form that wasn’t saved outlives its tab");
} finally {
  await browser?.close();
  stop();
  await Promise.race([closed, new Promise((ok) => setTimeout(ok, 1500))]);
  if (server && server.exitCode === null) stop("SIGKILL");
  await closed;
  rmSync(data, { recursive: true, force: true });
  process.removeListener("exit", onExit);
}
console.log(failures.length ? `\n${failures.length} check(s) failed` : "\nall checks passed");
process.exitCode = failures.length ? 1 : 0;
