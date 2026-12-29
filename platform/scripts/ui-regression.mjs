// Researcher workflows against a disposable backend; --audit also checks WCAG,
// themes, responsive layouts and scroll reach. Build the platform first.
//   node scripts/ui-regression.mjs [--audit] [--only manual,chat-recovery] [--jobs 4]
import { spawn, spawnSync } from "node:child_process";
import { mkdtempSync, existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { parseArgs } from "node:util";
import { chromium, expect, webkit } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

const ROOT = resolve(import.meta.dirname, "..", "..");
const extension = JSON.parse(readFileSync(join(ROOT, "extension", "package.json"), "utf8"));
const { values } = parseArgs({ options: { dist: { type: "string" }, screenshots: { type: "string" }, audit: { type: "boolean", default: false }, browser: { type: "string", default: "chromium" }, only: { type: "string" }, jobs: { type: "string", default: "4" } } });
const engine = { chromium, webkit }[values.browser];
if (engine !== chromium && engine !== webkit) throw new Error("Use --browser chromium or --browser webkit");
const DIST = values.dist ?? process.env.UI_DIST ?? join(ROOT, "platform", "dist");
if (values.screenshots) mkdirSync(values.screenshots, { recursive: true });
if (!existsSync(join(DIST, "index.html"))) {
  console.error(`No built app at ${DIST}. Run: npm --prefix platform run build`);
  process.exit(2);
}

const freePort = () =>
  new Promise((ok, fail) => {
    const s = createServer();
    s.listen(0, "127.0.0.1", () => {
      const { port } = s.address();
      s.close(() => ok(port));
    });
    s.on("error", fail);
  });

const port = await freePort();
const base = `http://127.0.0.1:${port}`;
const data = mkdtempSync(join(tmpdir(), "ui-regression-"));
const evidenceFixtures = [
  { paperId: "fixture-a", title: "Fixture: AI assistance and debugging", authors: [{ name: "Ada Example" }], year: 2026, venue: "Fixture journal", externalIds: { ArXiv: "2601.00001" }, citationCount: 12, abstract: "Synthetic browser fixture. A counterbalanced developer study compares assisted and unassisted debugging. Task duration and reported workload are distinct outcomes." },
  { paperId: "fixture-b", title: "Fixture: Workload during code review", authors: [{ name: "Bryn Example" }], year: 2024, externalIds: { DOI: "10.1234/fixture" }, citationCount: 4, abstract: "Synthetic browser fixture. Developers report workload while reviewing code. This text exercises paper filtering and reading." },
  { paperId: "fixture-c", title: "Fixture: Related debugging study", authors: [{ name: "Casey Example" }], year: 2023, externalIds: { DOI: "10.1234/related" }, citationCount: 7, abstract: "Synthetic browser fixture for inspecting and adding a related paper from the literature map." },
];
evidenceFixtures[0].authors.push(...Array.from({ length: 39 }, (_, index) => ({ name: `Fixture Collaborator ${index + 1}` })));
evidenceFixtures[0].abstract = `${evidenceFixtures[0].abstract}\n\n` + "A long synthetic abstract exercises the reader without changing the study workspace geometry. \\textsc{Fixture Research} remains readable while its original source text stays intact. ".repeat(24);
const collectionFixtures = Array.from({ length: 14 }, (_, index) => ({ ...evidenceFixtures[1], paperId: `fixture-collection-${index}`, title: `Fixture: Collection paper ${index + 1}`, year: 2025, externalIds: { ArXiv: `2601.${String(index + 101).padStart(5, "0")}` } }));
evidenceFixtures.push(...collectionFixtures);
writeFileSync(join(data, "metadata.json"), JSON.stringify(evidenceFixtures));
const server = spawn("uv", ["run", "python", "-c", `
import json, os, urllib.parse
from pathlib import Path
import uvicorn
from middleware import semantic_scholar
from middleware.app import create_app
from middleware.settings import Settings
records = json.loads(Path(os.environ["UI_METADATA_FIXTURE"]).read_text())
def metadata(url):
    url = urllib.parse.unquote(url).lower()
    if "/references" in url:
        return {"data": [{"citedPaper": records[2]}]}
    if "/citations" in url:
        return {"data": []}
    if "forpaper" in url:
        return {"recommendedPapers": []}
    for row in records:
        if any(urllib.parse.urlsplit(url).path.endswith("/paper/" + kind.lower() + ":" + str(ident).lower()) for kind, ident in row["externalIds"].items()):
            return row
    raise semantic_scholar.SemanticScholarError("No synthetic fixture for this paper", status=404)
semantic_scholar.get_json = metadata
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
    // An address nothing answers: the chat is offered, and every reply is a fixture.
    LLM_API_KEY: "fixture",
    LLM_BASE_URL: "http://127.0.0.1:9/v1",
    UI_METADATA_FIXTURE: join(data, "metadata.json"),
  },
  detached: process.platform !== "win32",
  stdio: "ignore",
});
const closed = new Promise((ok) => server.once("close", ok));
const stop = (signal = "SIGTERM") => {
  try {
    if (server.pid && process.platform !== "win32") process.kill(-server.pid, signal);
    else server.kill(signal);
  } catch (error) { if (error.code !== "ESRCH") throw error; }
};
const onExit = () => stop();
process.on("exit", onExit);
let browser;
const failures = [];
const auditResults = [];
const check = (ok, message) => {
  console.log(`${ok ? "PASS" : "FAIL"}: ${message}`);
  if (!ok) failures.push(message);
};

const auditPage = async (page, label) => {
  if (!values.audit) return;
  await page.bringToFront();
  for (const [theme, width, height] of [["light", 1280, 800], ["dark", 1280, 800], ["light", 390, 844], ["dark", 390, 844], ["light", 768, 1024], ["light", 360, 800], ["dark", 320, 568]]) {
    await page.setViewportSize({ width, height });
    await page.evaluate((theme) => document.documentElement.setAttribute("data-theme", theme), theme);
    await page.evaluate(async () => {
      await document.fonts.ready;
      await new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)));
    });
    // A page behind another one doesn't run its transitions, so waiting for them could take forever.
    await page.evaluate(() => document.getAnimations().forEach((animation) => animation instanceof CSSTransition && animation.finish()));
    const result = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]).analyze();
    const geometry = await page.evaluate(() => {
      const scrollers = [...document.querySelectorAll("*")].filter((el) => el.clientHeight > 0 && el.scrollHeight > el.clientHeight + 2 && /auto|scroll/.test(getComputedStyle(el).overflowY));
      const scrollChecks = scrollers.map((el) => {
        const before = el.scrollTop;
        el.scrollTop = el.scrollHeight;
        const reachable = el.scrollTop >= el.scrollHeight - el.clientHeight - 2;
        el.scrollTop = before;
        return reachable;
      });
      const root = document.documentElement;
      const body = document.body;
      return {
        overflow: root.scrollWidth > innerWidth + 1,
        verticalOverflow: Math.max(root.scrollHeight, body.scrollHeight) > innerHeight + 1,
        rootOverscrollContained: getComputedStyle(root).overscrollBehaviorY === "none",
        scrollChecks,
      };
    });
    const where = `${label}, ${theme}, ${width}px`;
    check(result.violations.length === 0, `${where}: WCAG 2.2 AA (${result.passes.length} rules passed; ${result.violations.length} violations)`);
    for (const violation of result.violations) {
      console.error(`${where}: ${violation.id}: ${violation.help}`);
      for (const node of violation.nodes) console.error(`  ${node.target.join(" ")}: ${node.failureSummary}`);
    }
    check(!geometry.overflow, `${where}: no horizontal page overflow`);
    check(!geometry.verticalOverflow, `${where}: the window has no vertical scroll`);
    check(geometry.rootOverscrollContained, `${where}: the document contains vertical overscroll`);
    check(geometry.scrollChecks.every(Boolean), `${where}: scroll regions reach their content (${geometry.scrollChecks.length})`);
    auditResults.push({ label, theme, width, passedRules: result.passes.length, violations: result.violations.map((item) => ({ id: item.id, impact: item.impact, targets: item.nodes.map((node) => node.target) })), ...geometry });
  }
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.evaluate(() => document.documentElement.setAttribute("data-theme", "light"));
};

const settleVisual = async (page) => {
  await page.evaluate(async () => {
    await document.fonts.ready;
    await new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)));
  });
  await page.waitForFunction(
    () => document.getAnimations().every((animation) => !(animation instanceof CSSTransition) || animation.playState !== "running"),
    null,
    { timeout: 5000 },
  );
};

const api = async (path, init) => {
  const res = await fetch(base + path, {
    ...init,
    headers: { "Content-Type": "application/json" },
  });
  if (!res.ok) throw new Error(`${init?.method ?? "GET"} ${path} -> ${res.status} ${await res.text()}`);
  return res.json();
};

try {
for (let i = 0; ; i++) {
  try {
    await api("/health");
    break;
  } catch {
    if (i > 60) throw new Error("backend did not start");
    await new Promise((r) => setTimeout(r, 500));
  }
}

const { protocol } = (await api("/templates")).find((design) => design.id === "with-and-without-ai");
protocol.tasks.forEach((task, i) => (task.description = `Fix seeded bug ${i + 1}.`));
/** A study with a template's protocol applied. */
const appliedStudy = async (name) => {
  const { id } = await api("/studies", { method: "POST", body: JSON.stringify({ name, protocol }) });
  const { compilationId } = await api(`/studies/${id}/conversation/compile`, { method: "POST", body: "{}" });
  await api(`/studies/${id}/conversation/approve`, {
    method: "POST",
    body: JSON.stringify({ compilationId, rationale: "Synthetic regression fixture", approvedBy: "Researcher" }),
  });
  return id;
};

const PROTOCOL_ONLY = /\/studies\/[^/]+\/(plan|status|dataset|live|enrollment)(\/|\?|$)/;
const RING_SCAN = () => {
  const sel = 'a[href],button:not([disabled]),input:not([type=hidden]):not([disabled]),textarea,select,[tabindex]:not([tabindex="-1"]),[role=slider],summary';
  const ring = (el) => {
    const s = getComputedStyle(el);
    return s.outlineStyle !== "none" && parseFloat(s.outlineWidth) > 0 && s.outlineColor !== "rgba(0, 0, 0, 0)";
  };
  const doubles = [];
  const els = [...document.querySelectorAll(sel)].filter((e) => e.offsetParent !== null);
  for (const el of els) {
    el.focus({ focusVisible: true });
    let n = 0;
    for (let node = el; node && node !== document.body; node = node.parentElement) if (ring(node)) n++;
    if (n > 1) doubles.push((el.getAttribute("aria-label") || el.textContent || el.tagName).trim().slice(0, 40));
  }
  return { focusable: els.length, doubles };
};

// Each workflow owns its studies and its browser context, so they can run side
// by side and one failure never hides another.
const sections = {
  "sign-in": async (context) => {
    const tokenContext = await browser.newContext({ viewport: { width: 320, height: 568 } });
    const tokenPage = await tokenContext.newPage();
    tokenPage.on("pageerror", (error) => check(false, `uncaught token sign-in error: ${error.message}`));
    const fixtureToken = "disposable-browser-token";
    await tokenPage.route(`${base}/auth/config`, (route) => route.fulfill({ json: { mode: "token" } }));
    await tokenPage.route(`${base}/studies`, async (route) =>
      (await route.request().allHeaders()).authorization === `Bearer ${fixtureToken}`
        ? route.continue()
        : route.fulfill({ status: 401, json: { detail: "Invalid session token" } }),
    );
    await tokenPage.goto(base + "/signin?next=%2Fhome");
    const tokenInput = tokenPage.getByLabel("Session token", { exact: true });
    await tokenInput.fill("incorrect-browser-token");
    await tokenInput.press("Enter");
    await expect(tokenPage.getByText("That session token wasn’t accepted.", { exact: false })).toBeVisible();
    await expect(tokenInput).toHaveAttribute("aria-invalid", "true");
    check(await tokenPage.evaluate(() => localStorage.getItem("middleware.token")) === null, "an incorrect token keeps the sign-in form and is never stored");
    await auditPage(tokenPage, "invalid session token");
    await tokenInput.fill(fixtureToken);
    await tokenInput.press("Enter");
    await expect(tokenPage.getByRole("heading", { name: "Studies", exact: true })).toBeVisible();
    check(new URL(tokenPage.url()).pathname === "/home", "correcting the token opens the requested page");
    await tokenPage.evaluate(() => localStorage.setItem("middleware.token", "expired-browser-token"));
    await tokenPage.reload();
    await expect(tokenPage.getByRole("heading", { name: "Sign in to StudyLoop", exact: true })).toBeVisible();
    await tokenInput.fill(fixtureToken);
    await tokenInput.press("Enter");
    await expect(tokenPage.getByRole("heading", { name: "Studies", exact: true })).toBeVisible();
    check(true, "a rejected stored token allows sign-in without clearing browser storage manually");
    await tokenPage.getByRole("link", { name: "Settings", exact: true }).press("Enter");
    await tokenPage.getByRole("button", { name: "Sign out", exact: true }).press("Enter");
    await expect(tokenPage.getByRole("heading", { name: "Sign in to StudyLoop", exact: true })).toBeVisible();
    check(true, "sign-out returns to the sign-in form");
    await tokenContext.close();
  },

  navigation: async (context) => {
    const navigation = await context.newPage();
    await navigation.emulateMedia({ reducedMotion: "reduce" });
    await navigation.setViewportSize({ width: 320, height: 568 });
    await navigation.goto(base + "/home");
    const skip = navigation.getByRole("link", { name: "Skip to main content" });
    await skip.press("Enter");
    await expect(navigation.getByRole("main")).toBeFocused();
    const main = navigation.getByRole("navigation", { name: "Main" });
    for (const name of ["Templates", "Studies"]) {
      await main.getByRole("link", { name, exact: true }).click();
      await expect(navigation.getByRole("heading", { level: 1, name, exact: true })).toBeVisible();
      await expect(main.getByRole("link", { name, exact: true })).toHaveAttribute("aria-current", "page");
    }
    await expect(navigation.getByRole("link", { name: "Settings", exact: true })).toBeInViewport({ ratio: 1 });
    check(await navigation.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "every page is one press away on a 320px phone, with nothing hidden behind a menu");
    await navigation.setViewportSize({ width: 1280, height: 800 });
    await navigation.evaluate(() => { document.documentElement.style.fontSize = "200%"; });
    await expect(navigation.getByRole("heading", { name: "Studies", exact: true })).toBeInViewport();
    check(await navigation.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "the study list reflows at 200% text size");
    await navigation.goto(base + "/studies/%E0%A4%A");
    await expect(navigation.getByRole("heading", { name: "Study not found", exact: true })).toBeVisible();
    await navigation.getByRole("link", { name: "Go to Studies", exact: true }).click();
    await expect(navigation.getByRole("heading", { name: "Studies", exact: true })).toBeVisible();
    check(true, "a malformed study URL offers a working return to Studies");
    await navigation.route("**/studies/down/summary", (route) => route.abort());
    await navigation.goto(base + "/studies/down");
    await expect(navigation.getByRole("heading", { name: "This study couldn’t be loaded", exact: true })).toBeVisible();
    await navigation.unroute("**/studies/down/summary");
    await navigation.getByRole("button", { name: "Try again", exact: true }).click();
    await expect(navigation.getByRole("heading", { name: "Study not found", exact: true })).toBeVisible();
    check(true, "a study the server didn't send can be tried again");
    await navigation.goto(base + "/studies");
    await expect(navigation).toHaveURL(base + "/home");
    await navigation.goto(base + "/no/such/page");
    await expect(navigation.getByRole("heading", { level: 1, name: "Page not found", exact: true })).toBeVisible();
    await expect(navigation.getByRole("navigation", { name: "Main" })).toBeVisible();
    check(true, "a study's address cut short opens the list, and an unknown one says so under the usual bar");
    await navigation.close();
  },

  evidence: async (context) => {
    const literature = await appliedStudy("Evidence browser fixtures");
    const evidence = await context.newPage();
    await evidence.goto(`${base}/studies/${literature}?tab=literature`);
    const paperInput = evidence.getByRole("textbox", { name: "Search words, link, DOI or arXiv ID", exact: true });
    await paperInput.fill("https://arxiv.org/abs/2601.00001");
    const addingPaper = evidence.waitForResponse((response) => response.url().endsWith(`/studies/${literature}/papers`) && response.request().method() === "POST");
    await paperInput.press("Enter");
    const addedPaper = await addingPaper;
    check(addedPaper.status() === 200, "Evidence accepts a pasted arXiv link");
    check(addedPaper.request().postDataJSON().arxivId === "2601.00001", "Evidence resolves the paper link to its scholarly identifier");
    if (!addedPaper.ok()) throw new Error("pasted paper link did not reach a successful lookup");
    await evidence.getByRole("heading", { name: evidenceFixtures[0].title, exact: true }).waitFor();
    await paperInput.fill("https://doi.org/10.1234/fixture");
    const addingDoi = evidence.waitForResponse((response) => response.url().endsWith(`/studies/${literature}/papers`) && response.request().method() === "POST");
    await paperInput.press("Enter");
    const addedDoi = await addingDoi;
    check(addedDoi.ok() && addedDoi.request().postDataJSON().doi === "10.1234/fixture", "Evidence accepts a pasted DOI link");
    await evidence.getByRole("heading", { name: evidenceFixtures[1].title, exact: true }).waitFor();
    const list = evidence.getByRole("list", { name: "Study papers", exact: true });
    await list.getByRole("button", { name: new RegExp(evidenceFixtures[0].title) }).click();
    const links = evidence.getByRole("region", { name: "Protocol links", exact: true });
    const targets = links.getByRole("checkbox");
    await targets.nth(0).check();
    await targets.nth(1).check();
    const storedLinks = async () => (await api(`/studies/${literature}/papers`)).find((paper) => paper.paperRef === "arxiv:2601.00001").links;
    await expect.poll(async () => (await storedLinks()).length).toBe(2);
    const savedLinks = await storedLinks();
    check(savedLinks.length === 2 && new Set(savedLinks).size === 2 && savedLinks.includes(protocol.researchQuestions[0].id), "protocol links save the chosen targets once each, by their protocol ids");
    check(await evidence.getByRole("link", { name: /2601\.00001/ }).getAttribute("href") === "https://arxiv.org/abs/2601.00001", "selected papers have a readable source link");
    await evidence.getByRole("radio", { name: /^Related / }).click();
    const related = evidence.getByRole("button", { name: new RegExp(evidenceFixtures[2].title) });
    await related.focus();
    await related.press("Space");
    await evidence.getByRole("heading", { name: evidenceFixtures[2].title, exact: true }).waitFor();
    check(await evidence.getByRole("button", { name: "Add to study", exact: true }).isVisible(), "related papers open with Space and can be added from their detail");
    await auditPage(evidence, "populated Evidence and related paper");
    if (values.screenshots) {
      await evidence.evaluate(() => { document.activeElement?.blur(); document.querySelector('[role="region"][aria-label="Literature"]').scrollTop = 0; });
      await evidence.screenshot({ path: join(values.screenshots, "evidence-populated-desktop.png"), fullPage: true });
      await evidence.setViewportSize({ width: 390, height: 844 });
      await evidence.screenshot({ path: join(values.screenshots, "evidence-populated-mobile.png"), fullPage: true });
      await evidence.setViewportSize({ width: 1280, height: 800 });
    }
    await evidence.getByRole("button", { name: "Add to study", exact: true }).click();
    await evidence.getByRole("button", { name: "Remove paper", exact: true }).click();
    await evidence.getByRole("button", { name: "Cancel", exact: true }).click();
    await expect(evidence.getByRole("dialog")).toHaveCount(0);
    check((await api(`/studies/${literature}/papers`)).length === 3, "canceling removal preserves the paper and its links");
    await evidence.getByRole("button", { name: "Remove paper", exact: true }).click();
    await evidence.getByRole("button", { name: "Remove from study", exact: true }).click();
    await expect(evidence.getByRole("dialog")).toBeHidden();
    await expect(evidence.getByTestId("announcer")).toContainText("removed from this study.");
    await expect(evidence.locator("[aria-current=true]:focus")).toHaveCount(1);
    check(true, "after a paper is removed, focus carries on at the next paper in the list");
    check((await api(`/studies/${literature}/papers`)).length === 2, "confirmed paper removal persists");
    await paperInput.fill("https://example.org/unrecognized-paper");
    await paperInput.press("Enter");
    check(await paperInput.getAttribute("aria-invalid") === "true", "unsupported paper links have an inline validation error");
    await paperInput.fill("2601.99999");
    await paperInput.press("Enter");
    await evidence.getByRole("alert").filter({ hasText: /couldn't find that paper/ }).waitFor();
    check(await paperInput.inputValue() === "2601.99999", "failed paper lookup preserves the entered identifier");
    await evidence.reload();
    await evidence.getByRole("list", { name: "Study papers", exact: true }).getByRole("button", { name: new RegExp(evidenceFixtures[0].title) }).click();
    await evidence.route(`${base}/studies/${literature}/papers`, async (route) => {
      if (route.request().method() === "GET") await route.fulfill({ status: 503, json: { detail: "Synthetic read failure" } });
      else await route.continue();
    });
    await evidence.getByRole("button", { name: "Plan", exact: true }).click();
    await evidence.getByRole("button", { name: "Literature", exact: true }).click();
    await evidence.getByRole("status").filter({ hasText: "The papers couldn’t be refreshed." }).waitFor();
    check(await evidence.getByRole("heading", { name: evidenceFixtures[0].title, exact: true }).isVisible(), "a failed refresh keeps the open paper and says so");
    await evidence.unroute(`${base}/studies/${literature}/papers`);
    await evidence.getByRole("button", { name: "Try again", exact: true }).click();
    await evidence.getByRole("status").filter({ hasText: "The papers couldn’t be refreshed." }).waitFor({ state: "hidden" });
    for (const record of collectionFixtures) await api(`/studies/${literature}/papers`, { method: "POST", body: JSON.stringify({ arxivId: record.externalIds.ArXiv }) });
    await evidence.reload();
    const collection = evidence.getByRole("list", { name: "Study papers", exact: true });
    const searchPapers = evidence.getByRole("searchbox", { name: "Search papers", exact: true });
    await searchPapers.fill("2024");
    check(await collection.getByRole("button").count() === 1 && await collection.getByRole("button", { name: new RegExp(evidenceFixtures[1].title) }).isVisible(), "study papers are searched by bibliographic information");
    await searchPapers.fill("");
    await collection.getByRole("button", { name: new RegExp(evidenceFixtures[0].title) }).click();
    const frameHeight = async () => evidence.getByRole("region", { name: "Paper details", exact: true }).evaluate((element) => element.getBoundingClientRect().height);
    const longHeight = await frameHeight();
    const listHeight = await collection.evaluate((element) => element.closest(".scroll-region").parentElement.getBoundingClientRect().height);
    check(Math.abs(longHeight - listHeight) <= 1, "desktop paper list and reader share one stable height");
    await collection.getByRole("button", { name: new RegExp(evidenceFixtures[1].title) }).click();
    check(Math.abs(await frameHeight() - longHeight) <= 1, "switching between short and long papers preserves the reading frame");
    await collection.getByRole("button", { name: new RegExp(evidenceFixtures[0].title) }).click();
    const content = evidence.getByRole("region", { name: "About this paper", exact: true });
    check((await content.innerText()).includes("et al.") && !(await content.innerText()).includes("\\textsc{"), "a long author list is shortened and abstract formatting stays readable");
    check(await collection.evaluate((element) => { const box = element.closest(".scroll-region"); return box.scrollHeight > box.clientHeight; }), "a growing paper collection scrolls within its frame");
    await content.evaluate((element) => { element.scrollTop = 0; });
    await auditPage(evidence, "bounded Evidence with long bibliography");
    if (values.screenshots) {
      await evidence.evaluate(() => { document.activeElement?.blur(); document.querySelector('[role="region"][aria-label="Literature"]').scrollTop = 0; });
      await evidence.screenshot({ path: join(values.screenshots, "evidence-long-desktop.png"), fullPage: true });
      await evidence.setViewportSize({ width: 390, height: 844 });
      await evidence.screenshot({ path: join(values.screenshots, "evidence-long-mobile.png"), fullPage: true });
      await evidence.setViewportSize({ width: 1280, height: 800 });
    }
    await evidence.getByLabel("Upload a PDF", { exact: true }).setInputFiles({ name: "not-a-pdf.pdf", mimeType: "application/pdf", buffer: Buffer.from("This is not PDF content.") });
    await evidence.getByRole("alert").waitFor();
    check(!/upload failed:|HTTP \d{3}/.test(await evidence.getByRole("alert").innerText()), "PDF errors explain the failed upload in readable language");
    await evidence.close();
  },

  tabs: async (context) => {
    const bare = (await api("/studies", { method: "POST", body: JSON.stringify({ name: "No protocol" }) })).id;
    const full = await appliedStudy("With protocol");
    for (const [label, id, hasProtocol] of [["no-protocol study", bare, false], ["protocol study", full, true]]) {
      for (const tab of ["protocol", "literature", "plan", "run", "data"]) {
        const page = await context.newPage();
        const requests = [];
        const consoleErrors = [];
        page.on("request", (r) => requests.push(new URL(r.url()).pathname));
        page.on("console", (m) => m.type() === "error" && consoleErrors.push(m.text()));
        await page.goto(`${base}/studies/${id}?tab=${tab}`);
        await page.waitForLoadState("networkidle");
        await page.waitForTimeout(200);
        const where = `${label}, ${tab} tab`;
        await auditPage(page, where);
        if (!hasProtocol) {
          const early = requests.filter((p) => PROTOCOL_ONLY.test(p));
          check(early.length === 0, `${where}: no request that needs a protocol (${[...new Set(early)].join(", ") || "none"})`);
          const red = await page.locator(".text-critical:visible").allTextContents();
          check(red.length === 0, `${where}: no red error text (${red.map((t) => t.trim().slice(0, 50)).join(" | ") || "none"})`);
          check(consoleErrors.length === 0, `${where}: no console errors (${consoleErrors.length})`);
          if (tab === "protocol") {
            const text = await page.locator("body").innerText();
            check(!/Leads|Steer mode|initiative|Examples and study tools/.test(text), `${where}: plain start-screen wording`);
          }
          if (tab === "literature") {
            check(await page.getByText("No papers yet", { exact: true }).isVisible(), `${where}: an empty library says so`);
          }
        }
        await page.evaluate(() => document.querySelectorAll("details:not([data-example-questions])").forEach((d) => (d.open = true)));
        const { focusable, doubles } = await page.evaluate(RING_SCAN);
        check(doubles.length === 0, `${where}: at most one focus ring per element (${focusable} focusable; stacked: ${doubles.join(", ") || "none"})`);
        if (values.screenshots) {
          await page.evaluate(() => {
            document.activeElement?.blur();
            document.querySelectorAll("*").forEach((element) => { element.scrollTop = 0; });
          });
          await settleVisual(page);
          await page.screenshot({ path: join(values.screenshots, `${hasProtocol ? "protocol" : "empty"}-${tab}-desktop.png`), fullPage: true });
          await page.setViewportSize({ width: 390, height: 844 });
          const mobile = await page.evaluate(RING_SCAN);
          check(mobile.doubles.length === 0, `${where}: no stacked focus rings on mobile`);
          await page.evaluate(() => {
            document.activeElement?.blur();
            document.querySelectorAll("*").forEach((element) => { element.scrollTop = 0; });
          });
          await settleVisual(page);
          await page.screenshot({ path: join(values.screenshots, `${hasProtocol ? "protocol" : "empty"}-${tab}-mobile.png`), fullPage: true });
        }
        await page.close();
      }
    }
  },

  pages: async (context) => {
    for (const path of ["/home", "/repertoire"]) {
      const page = await context.newPage();
      await page.goto(base + path);
      await page.waitForLoadState("networkidle");
      await auditPage(page, path);
      if (path === "/home") {
        check(await page.getByRole("heading", { name: "Studies", exact: true }).isVisible(), "home opens the study list");
      }
      if (path === "/repertoire") {
        await expect(page.getByRole("listitem").first()).toBeVisible();
        const designs = page.getByRole("listitem");
        for (const design of await designs.all()) await expect(design).toHaveText(/\d participants/);
        await designs.first().getByRole("button").first().click();
        await auditPage(page, "template details");
        await expect(page.getByRole("dialog").getByRole("heading", { name: "Watch out for" })).toBeVisible();
        await page.getByRole("dialog").getByRole("button", { name: "Close" }).first().click();
        check((await designs.count()) >= 12, "every template says how many people it needs, and its details name its main risk");
      }
      const { focusable, doubles } = await page.evaluate(RING_SCAN);
      check(doubles.length === 0, `${path}: at most one focus ring per element (${focusable} focusable; stacked: ${doubles.join(", ") || "none"})`);
      if (values.screenshots) {
        await page.evaluate(() => {
          document.activeElement?.blur();
          document.querySelectorAll("*").forEach((element) => { element.scrollTop = 0; });
        });
        await page.screenshot({ path: join(values.screenshots, `${path.replaceAll("/", "-")}-desktop.png`), fullPage: true });
        await page.setViewportSize({ width: 390, height: 844 });
        await page.screenshot({ path: join(values.screenshots, `${path.replaceAll("/", "-")}-mobile.png`), fullPage: true });
      }
      await page.close();
    }
  },

  "many-studies": async (context) => {
    const page = await context.newPage();
    await page.route(`${base}/studies`, (route) => route.fulfill({
      json: Array.from({ length: 1080 }, (_, index) => {
        const number = String(index + 1).padStart(4, "0");
        return { id: `study-${number}`, name: `Study ${number}`, hasProtocol: false };
      }),
    }));
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto(`${base}/home`);
    const results = page.getByRole("list", { name: "Study results" });
    const search = page.getByRole("searchbox", { name: "Search studies" });
    await expect(results.getByRole("listitem")).toHaveCount(25);
    await page.getByRole("button", { name: "Next studies page" }).click();
    await expect(results.getByRole("link", { name: /^Study 0026/ })).toBeVisible();
    await search.fill("study 1080");
    await expect(results.getByRole("listitem")).toHaveCount(1);
    await expect(results.getByRole("link", { name: /^Study 1080/ })).toBeVisible();
    await search.fill("no match");
    await expect(page.getByText("No matching studies.", { exact: true })).toBeVisible();
    await search.fill("");
    await expect(results.getByRole("link", { name: /^Study 0001/ })).toBeVisible();
    if (values.screenshots) {
      await settleVisual(page);
      await page.screenshot({ path: join(values.screenshots, "study-list-1080-mobile.png") });
    }
    check(true, "a 1080-study workspace can page, search, and clear its filter");
    await page.close();
  },

  theme: async (context) => {
    const page = await context.newPage();
    // Light is the default, even on a computer set to dark.
    await page.emulateMedia({ colorScheme: "dark" });
    await page.goto(base + "/settings");
    const applied = () => page.evaluate(() => document.documentElement.dataset.theme);
    check((await applied()) === "light", `light is the default theme on a dark computer (applied ${await applied()})`);
    const choice = (name) => page.getByRole("radiogroup", { name: "Appearance" }).getByRole("radio", { name, exact: true });
    await expect(choice("Light")).toBeChecked();
    await choice("Light").press("ArrowRight");
    await expect(choice("Dark")).toBeChecked();
    check((await applied()) === "dark", "Settings changes the appearance from the keyboard");
    await page.reload();
    await expect(choice("Dark")).toBeChecked();
    check((await applied()) === "dark", "the chosen appearance is kept and shown as chosen");
    await expect(page.getByRole("heading", { level: 2, name: "Assistant" })).toBeVisible();
    await auditPage(page, "settings");
    await page.close();
  },

  manual: async (context) => {
    const bare = (await api("/studies", { method: "POST", body: JSON.stringify({ name: "Manual entry fixture" }) })).id;
    const page = await context.newPage();
    const requests = [];
    page.on("request", (request) => requests.push(new URL(request.url()).pathname));
    await page.goto(`${base}/studies/${bare}?tab=plan`);
    await page.waitForLoadState("networkidle");
    for (const name of ["Run", "Data", "Protocol", "Plan", "Run", "Data"]) {
      await page.getByRole("button", { name, exact: true }).click();
      await page.waitForTimeout(100);
    }
    await page.waitForTimeout(16_000);
    check(!requests.some((path) => PROTOCOL_ONLY.test(path)), "empty study: revisits and polling never request a protocol-dependent route");
    await page.getByRole("button", { name: "Protocol", exact: true }).click();
    await page.getByRole("button", { name: /^(Edit details|Enter protocol details)$/ }).first().click();
    for (const [id, text] of Object.entries({
      "manual-title": "Manual browser study", "manual-rq-0": "Does AI change task completion time?",
      "manual-condition-0": "ai-assisted", "manual-condition-1": "unassisted",
      "manual-participants": "Python developers", "manual-planned": "12",
      "manual-minutes": "45", "manual-task": "Fix a small Python maintenance task",
    })) await page.locator(`#${id}`).fill(text);
    await page.getByRole("button", { name: "Add research question", exact: true }).click();
    await page.locator("#manual-rq-1").fill("does ai change task completion time?");
    await page.locator("#manual-condition-1").fill("AI-assisted");
    await page.getByRole("combobox", { name: "Study design", exact: true }).click();
    await page.getByRole("option", { name: /^Between-subjects/ }).click();
    await page.locator("#manual-planned").fill("4");
    await page.getByRole("checkbox", { name: /^StudyCode in VS Code/ }).check();
    await page.getByRole("checkbox", { name: /^Time to first passing test/ }).check();
    const submitted = () => requests.filter((path) => path.endsWith("/quick-protocol")).length;
    const beforeInvalid = submitted();
    await page.getByRole("button", { name: "Save draft", exact: true }).click();
    await page.getByRole("group", { name: "3 things to fix before saving" }).waitFor();
    for (const id of ["manual-rq-1", "manual-condition-1", "manual-planned"]) {
      check(await page.locator(`#${id}`).getAttribute("aria-invalid") === "true", `${id}: invalid input has an inline error`);
    }
    check(submitted() === beforeInvalid, "duplicate questions, conditions and insufficient group size are caught before saving");
    await page.getByRole("link", { name: "Planned participants", exact: true }).click();
    check(await page.locator("#manual-planned").evaluate((element) => element === document.activeElement), "validation summary returns focus to the field to fix");
    await page.getByRole("button", { name: "Remove research question 2", exact: true }).click();
    await page.locator("#manual-condition-1").fill("unassisted");
    await page.getByRole("combobox", { name: "Study design", exact: true }).click();
    await page.getByRole("option", { name: /^Within-subjects/ }).click();
    await page.locator("#manual-planned").fill("12");
    await page.getByRole("checkbox", { name: /^StudyCode in VS Code/ }).check();
    await page.getByRole("checkbox", { name: /^Time to first passing test/ }).check();
    await page.locator("#manual-other-outcomes").fill("mental demand");
    const suggestedMeasure = page.getByRole("button", { name: "Add mental demand", exact: true });
    await suggestedMeasure.waitFor({ timeout: 5000 }).catch(() => {});
    check(await suggestedMeasure.count() === 1, "manual outcomes: supported catalog suggestion is offered");
    if (await suggestedMeasure.count()) {
      await suggestedMeasure.click();
      check(await page.locator("#manual-other-outcomes").evaluate((element) => element === document.activeElement), "adding a measure returns keyboard focus to the outcomes field");
    }
    else await page.locator("#manual-other-outcomes").fill("");
    const dialogRings = await page.evaluate(RING_SCAN);
    check(dialogRings.doubles.length === 0, `manual protocol dialog: no stacked focus rings (${dialogRings.doubles.join(", ") || "none"})`);
    await auditPage(page, "manual protocol dialog");
    const savedManual = page.waitForResponse((response) => response.url().endsWith(`/studies/${bare}/quick-protocol`) && response.request().method() === "POST");
    await page.getByRole("button", { name: "Save draft", exact: true }).click();
    const savedResponse = await savedManual;
    const savedPayload = await savedResponse.json();
    check(savedPayload.protocol?.protocolVersion === 7, "manual outcomes: confirmed catalog choices save a v7 protocol");
    // Saving opens the review.
    await page.getByRole("dialog", { name: "Review protocol" }).waitFor();
    await expect(page.getByRole("region", { name: "Threats to validity" })).toContainText("so they repeat a task and practice affects the comparison");
    check(true, "review explains repeated-task risk before applying a within-subjects protocol");
    await auditPage(page, "protocol review dialog");
    const approvalPath = `${base}/studies/${bare}/conversation/approve`;
    const staleDraft = "The draft changed. Review the refreshed protocol before applying it.";
    await page.route(approvalPath, (route) => route.fulfill({
      status: 409,
      json: { detail: staleDraft },
    }), { times: 1 });
    const draftReview = page.getByRole("dialog", { name: "Review protocol" });
    await page.setViewportSize({ width: 320, height: 568 });
    await draftReview.getByRole("button", { name: "Apply protocol", exact: true }).click();
    await expect(draftReview.getByRole("alert")).toHaveText(staleDraft);
    await expect(draftReview.getByRole("button", { name: "Apply protocol", exact: true })).toBeEnabled();
    check(true, "a stale approval shows its error inside the mobile review and requires explicit reapproval");
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.getByRole("button", { name: "Apply protocol", exact: true }).click();
    await page.getByRole("dialog").getByRole("link", { name: "Plan recruitment" }).waitFor();
    await page.getByRole("button", { name: "Close", exact: true }).click();
    await expect(page.getByRole("dialog")).toHaveCount(0);
    await page.getByRole("button", { name: "Protocol", exact: true }).click();
    await page.getByRole("button", { name: "Plan", exact: true }).click();
    await page.getByRole("heading", { name: "Plan participant recruitment" }).waitFor();
    await page.getByRole("button", { name: "More…" }).click();
    const outcomeDistribution = page.getByRole("combobox", { name: "Distribution", exact: true });
    await expect(outcomeDistribution).toBeEnabled();
    await outcomeDistribution.press("Enter");
    const outcomeOptions = page.getByRole("listbox");
    await expect(outcomeOptions).toBeVisible();
    check(
      await outcomeOptions.getByRole("option", { name: "Log-normal (completion times)", exact: true }).count() === 0,
      "paired Wilcoxon plans do not offer unsupported log-normal assumptions",
    );
    check(
      await page.getByText("Wilcoxon signed-rank can’t assume log-normal here.").count() === 1,
      "paired planner explains why log-normal assumptions are unavailable for Wilcoxon",
    );
    // An outside press can dismiss the listbox without submitting the form.
    await page.keyboard.press("Escape");
    await expect(outcomeOptions).toBeHidden();
    await page.getByRole("button", { name: "Done" }).click();
    check(
      await page.getByRole("spinbutton", { name: "Effect to detect" }).evaluate((field) => field.closest(".field").textContent.includes("min")) &&
        await page.getByRole("spinbutton", { name: "SD of differences" }).evaluate((field) => field.closest(".field").textContent.includes("min")),
      "paired raw completion-time assumptions state their outcome units",
    );
    await page.getByRole("spinbutton", { name: "Effect to detect" }).fill("5");
    await page.getByRole("spinbutton", { name: "SD of differences" }).fill("10");
    const manualPlanResponse = page.waitForResponse((response) =>
      response.url().endsWith(`/studies/${bare}/plan`) && response.request().method() === "POST",
    );
    await page.getByRole("button", { name: "Calculate and save plan", exact: true }).click();
    const pairedPlanResponse = await manualPlanResponse;
    check(pairedPlanResponse.status() === 200, "paired manual protocol saves a supported recruitment plan");
    const pairedPlanFixture = await pairedPlanResponse.json();
    await page.getByRole("heading", { name: /^Recruit \d+ participants/ }).waitFor();
    check(true, "manual entry and Apply unlock Plan without reloading the page");

    const plannerPath = `${base}/studies/${bare}/plan`;
    let plannerFixtureMode = "saved-wilcoxon-log-normal";
    await page.route(plannerPath, async (route) => {
      if (plannerFixtureMode === "live") return route.continue();
      if (route.request().method() === "GET") {
        const response = await route.fetch();
        const doc = await response.json();
        if (plannerFixtureMode === "saved-wilcoxon-log-normal") {
          doc.plans[0].inputs.distribution = "log-normal";
          await route.fulfill({ response, json: doc });
          return;
        }
        const measure = doc.protocol.measures.find((item) => typeof item === "object");
        measure.analysisRecipe = "mean-comparison";
        measure.analysisScale = "log";
        doc.plans = [{
          ...doc.plans[0],
          measureId: measure.id,
          inputs: {
            ...doc.plans[0].inputs,
            test: "paired-t",
            distribution: "log-normal",
          },
        }];
        await route.fulfill({ response, json: doc });
        return;
      }
      if (route.request().method() === "POST") {
        if (plannerFixtureMode !== "paired-t-log-scale") return route.continue();
        const body = route.request().postDataJSON();
        check(
          body.test === "paired-t" && body.distribution === "log-normal",
          "paired t planner submits log-normal assumptions for a declared log-scale outcome",
        );
        await route.fulfill({
          status: 200,
          json: {
            ...pairedPlanFixture,
            inputs: body,
            measureId: body.measure_id,
            planId: 9001,
          },
        });
        return;
      }
      await route.continue();
    });
    await page.getByRole("button", { name: "Run", exact: true }).click();
    await page.getByRole("button", { name: "Protocol", exact: true }).click();
    await page.getByRole("button", { name: "Plan", exact: true }).click();
    await page.getByRole("button", { name: "More…" }).click();
    await expect(outcomeDistribution).toHaveText("Normal");
    await page.getByRole("button", { name: "Done" }).click();
    check(true, "an older unsupported paired Wilcoxon log-normal plan reopens on supported assumptions");

    plannerFixtureMode = "paired-t-log-scale";
    await page.getByRole("button", { name: "Run", exact: true }).click();
    await page.getByRole("button", { name: "Protocol", exact: true }).click();
    await page.getByRole("button", { name: "Plan", exact: true }).click();
    await page.getByRole("button", { name: "More…" }).click();
    await expect(outcomeDistribution).toHaveText("Log-normal (completion times)");
    await outcomeDistribution.click();
    check(
      await page.getByRole("option", { name: "Log-normal (completion times)", exact: true }).count() === 1 &&
        await page.getByRole("option", { name: "Ordinal (Likert ratings)", exact: true }).count() === 0,
      "paired t on a log-scale outcome offers only its supported log-normal assumptions",
    );
    await page.keyboard.press("Escape");
    await page.getByRole("button", { name: "Done" }).click();
    check(
      await page.getByRole("button", { name: "Calculate and save plan", exact: true }).isEnabled(),
      "a paired t test with a declared log-scale measure remains plannable",
    );
    await page.getByRole("button", { name: "More…" }).click();
    const periodEffect = page.getByRole("spinbutton", { name: "Period effect", exact: true });
    await periodEffect.fill("0.2");
    await page.getByRole("button", { name: "Done" }).click();
    let planPosts = 0;
    const countPlans = (request) => { if (request.url() === plannerPath && request.method() === "POST") planPosts++; };
    page.on("request", countPlans);
    await page.getByRole("button", { name: "Calculate and save plan", exact: true }).click();
    await expect(periodEffect).toBeFocused();
    check(
      planPosts === 0 && await periodEffect.getAttribute("aria-invalid") === "true" &&
        await page.getByText("The t-test assumes no period effect. Set this to 0.", { exact: true }).isVisible(),
      "paired t planning blocks unsupported nonzero period effects before submission",
    );
    page.off("request", countPlans);
    await periodEffect.fill("0");
    await page.getByRole("button", { name: "Done" }).click();
    const pairedLogResponse = page.waitForResponse((response) =>
      response.url().endsWith(`/studies/${bare}/plan`) && response.request().method() === "POST",
    );
    await page.getByRole("button", { name: "Calculate and save plan", exact: true }).click();
    check((await pairedLogResponse).status() === 200, "paired log-scale t planning succeeds through the supported UI path");
    await page.getByRole("heading", { name: /^Recruit \d+ participants/ }).waitFor();
    plannerFixtureMode = "live";
    await page.unroute(plannerPath);

    await page.getByRole("button", { name: "Run", exact: true }).click();
    await page.waitForLoadState("networkidle");
    await auditPage(page, "typed protocol Run");
    check(!await page.getByText("Set up and apply a protocol before creating participant links.", { exact: false }).isVisible(), "manual save unlocks Run without reloading");
    await page.getByRole("button", { name: "Create participant links", exact: true }).click();
    await page.getByLabel("How many", { exact: true }).fill("0");
    await page.getByRole("button", { name: "Create", exact: true }).click();
    check(await page.getByText("Enter a whole number from 1 to 100.", { exact: true }).isVisible(), "participant link count rejects zero before creating links");
    await page.getByLabel("How many", { exact: true }).fill("2");
    await auditPage(page, "create participant links dialog");
    await page.getByRole("button", { name: "Create", exact: true }).click();
    await page.getByRole("heading", { name: "2 links created", exact: true }).waitFor();
    // The page behind the dialog has such a button too, once its list is up to date.
    const copies = page.getByRole("list", { name: "New links" }).getByRole("button", { name: /^Copy invitation for P\d+$/ });
    await copies.nth(1).waitFor();
    check(await copies.count() === 2, "participant links mint from the saved protocol");
    await auditPage(page, "created participant links dialog");
    await page.getByRole("button", { name: "Done", exact: true }).click();
    const release = await page.getByRole("link", { name: extension.displayName, exact: true }).getAttribute("href");
    const editorLinks = [];
    for (const participant of ["P01", "P02"]) {
      await page.getByRole("list", { name: "Sessions" }).getByRole("button", { name: new RegExp(`^${participant} Session 1`) }).click();
      await page.getByRole("button", { name: `More for ${participant}`, exact: true }).click();
      editorLinks.push(await page.getByRole("menuitem", { name: "Open in VS Code on this computer" }).getAttribute("href"));
      await page.keyboard.press("Escape");
      await expect(page.getByRole("menu")).toHaveCount(0);
    }
    check(editorLinks.length === 2 && editorLinks.every((href) => {
      const link = new URL(href);
      return link.protocol === "vscode:" && link.hostname === `${extension.publisher}.${extension.name}` && link.searchParams.get("c")?.startsWith(base + "#");
    }), "participant links open the installed extension with the correct enrollment token");
    check(release?.startsWith(extension.repository.url.replace(/\.git$/, "")), "extension download points to its release repository");
    await page.getByRole("button", { name: "Data", exact: true }).click();
    await page.getByText(/^No sessions yet\./).waitFor();
    check(await page.getByRole("link", { name: "Open Run", exact: true }).isVisible(), "before the first session Data points to Run");
    check(await page.getByText("Download study records", { exact: true }).count() === 0, "study downloads live in the header Export menu, not the Data tab");
    await auditPage(page, "typed protocol Data");
    const measured = page.getByRole("region", { name: "Measurements", exact: true });
    const checksPath = `/studies/${bare}/outcome-checks`;
    const pairingToken = new URL(editorLinks[0]).searchParams.get("c").split("#").at(-1);
    const paired = await api("/pair/redeem", { method: "POST", body: JSON.stringify({ token: pairingToken }) });
    const participantHeaders = { "Content-Type": "application/json", Authorization: `Bearer ${paired.sessionCredential}` };
    const captureEvent = async (sessionId, seq, payload) => {
      const configResponse = await fetch(`${base}/studies/${bare}/capture-config?sessionId=${sessionId}`, { headers: participantHeaders });
      if (!configResponse.ok) throw new Error("Rehearsal capture configuration failed");
      const config = await configResponse.json();
      const response = await fetch(`${base}/ingest/events`, { method: "POST", headers: participantHeaders, body: JSON.stringify([
        { sessionId, seq, v: 6, ts: new Date(Date.now() + seq).toISOString(), source: "task-harness", taskId: config.block.taskId, type: "task_outcome", payload },
      ]) });
      if (!response.ok) throw new Error("Rehearsal event ingest failed");
    };
    const captureFlaggedEvent = async (sessionId) => {
      const configResponse = await fetch(`${base}/studies/${bare}/capture-config?sessionId=${sessionId}`, { headers: participantHeaders });
      if (!configResponse.ok) throw new Error("Flagged rehearsal configuration failed");
      const config = await configResponse.json();
      const response = await fetch(`${base}/ingest/events`, { method: "POST", headers: participantHeaders, body: JSON.stringify([
        {
          sessionId, seq: 0, v: 6, ts: new Date().toISOString(), source: "task-harness",
          participantId: "P99", condition: config.block.condition, taskId: config.block.taskId,
          type: "edit_burst", payload: { charsAdded: 80, charsDeleted: 0, linesTouched: 1, durationMs: 1000, origin: "human" },
        },
      ]) });
      if (!response.ok) throw new Error("Flagged rehearsal event ingest failed");
    };
    await captureEvent("browser-outcome-rehearsal-a", 0, { passed: true, failed: 0, total: 0 });
    await page.route(`**${checksPath}`, (route) => route.abort("failed"));
    await page.reload();
    await page.getByRole("alert").filter({ hasText: "couldn’t be loaded" }).waitFor();
    await page.unroute(`**${checksPath}`);
    await page.getByRole("button", { name: "Try again", exact: true }).click();
    await expect(measured.getByRole("heading", { name: "Recorded in no session" })).toBeVisible();
    await expect(measured).toContainText("No complete test run was recorded. Check that the tests run and report how many passed.");
    check(true, "a passing result with no tests behind it is not counted, and says what to do");
    await auditPage(page, "a measure nothing was recorded for");
    await captureEvent("browser-outcome-rehearsal-a", 1, { passed: true, failed: 0, total: 3, firstGreenMs: 1000 });
    await captureEvent("browser-outcome-rehearsal-b", 0, { passed: true, failed: 0, total: 3, firstGreenMs: 1200 });
    await page.reload();
    await expect(measured.getByRole("heading", { name: "Recorded in every session" })).toBeVisible();
    await expect(measured).toContainText("1 participant is complete in all their conditions.");
    check(true, "once the tests are reported, both sessions count and make one pair");
    await page.getByRole("button", { name: "Run", exact: true }).click();
    const sessionList = page.getByRole("list", { name: "Sessions", exact: true });
    await expect(sessionList.getByRole("img", { name: "Needs a look" })).toHaveCount(2);
    check(true, "a running session that sends nothing from the editor is worth a look at once");
    const flaggedSessionId = "browser-flagged-integrity";
    await captureFlaggedEvent(flaggedSessionId);
    const integrityStatus = await api(`/studies/${bare}/status`);
    const integritySession = integrityStatus.sessions.find((session) => session.sessionId === flaggedSessionId);
    check(integritySession?.missingEvents === 0 && integritySession.flaggedEvents > 0, "integrity fixture has complete event sequencing and flagged events");
    await page.reload();
    await sessionList.getByRole("button", { name: /^P01 Session 3 Needs a look/ }).click();
    const pane = page.getByRole("region", { name: /^P01 / });
    await expect(pane).toContainText("1 event from another participant’s link");
    await expect(pane).toContainText("Check who took part before including this session.");
    await expect(pane).not.toContainText("AI-use signal");
    check(true, "a complete recording with events from another link is marked as worth a look");
    await pane.getByRole("combobox", { name: "In the analysis", exact: true }).click();
    await page.getByRole("option", { name: "Exclude", exact: true }).click();
    await pane.getByRole("textbox", { name: "Reason", exact: true }).fill("Synthetic browser fixture: exclude flagged capture from analysis.");
    await pane.getByRole("button", { name: "Save decision", exact: true }).click();
    await pane.getByText("Saved", { exact: true }).waitFor();
    await expect(page.getByRole("button", { name: "2 need a look", exact: true })).toBeVisible();
    check(await pane.getByRole("textbox", { name: "Reason", exact: true }).isVisible(), "saving a decision keeps the session open and leaves one less to look at");
    await auditPage(page, "a session with a decision in Run");
    const flaggedDecision = await api(`/studies/${bare}/plan`);
    check(flaggedDecision.decisions[flaggedSessionId]?.decision === "exclude", "the flagged session exclusion is persisted in the study plan");
    const annotatedRows = (await api(`/studies/${bare}/dataset`)).rows.filter((row) => row.sessionId === flaggedSessionId);
    check(annotatedRows.length > 0 && annotatedRows.every((row) => row.inclusionDecision === "exclude"), "excluded raw rows retain their decision for downstream filtering");
    await page.getByRole("button", { name: "Data", exact: true }).click();
    await expect(measured.getByRole("heading", { name: "Recorded in 2 of 3 sessions" })).toBeVisible();
    await measured.getByRole("link", { name: "P01, session 3", exact: true }).click();
    await expect(page.getByRole("region", { name: /^P01 / })).toContainText("Check who took part before including this session.");
    check(true, "Data names the session that isn’t complete and opens it in Run");
    await page.getByRole("button", { name: "Data", exact: true }).click();
    for (const name of ["Data (.zip)", "Study file (.yaml)", "Replication kit"]) {
      const download = page.waitForEvent("download");
      await page.getByRole("button", { name: "Export study", exact: true }).click();
      await page.getByRole("menuitem", { name: new RegExp(`^${name.replace(/[.()]/g, "\\$&")}`) }).click();
      const file = await download;
      check(await file.failure() === null, `${name}: generated download completes`);
    }
    check(true, "manual save unlocks Data without reloading");
    await page.close();
  },

  template: async (context) => {
    const starter = await context.newPage();
    await starter.goto(`${base}/repertoire`);
    await starter.getByRole("button", { name: /^Use this template: / }).first().click();
    // A template opens as an unapplied draft; Plan unlocks after Apply.
    await starter.getByRole("heading", { name: "Protocol", exact: true }).waitFor();
    await auditPage(starter, "template study before apply");
    await starter.getByRole("button", { name: "Review protocol", exact: true }).last().click();
    await expect(starter.getByRole("dialog", { name: "Review protocol" }).getByText("Not applied yet.")).toBeVisible();
    // What the template can't know has to be filled in before it can be applied.
    const starterReview = starter.getByRole("dialog", { name: "Review protocol" });
    const apply = starterReview.getByRole("button", { name: "Apply protocol", exact: true });
    await expect(apply).toHaveAttribute("aria-disabled", "true");
    await starterReview.getByRole("button", { name: /^Fix: Task 1/ }).click();
    await expect(starter.locator("#manual-task")).toBeFocused();
    await starter.locator("#manual-task").fill("Find the opening hours.");
    await starter.locator("#manual-task-desc-1").fill("Find out how to get there.");
    await starter.getByRole("button", { name: "Save draft", exact: true }).click();
    await expect(apply).not.toHaveAttribute("aria-disabled", "true");
    await apply.click();
    await starter.getByRole("dialog").getByRole("link", { name: "Plan recruitment" }).click();
    await expect(starter.getByRole("dialog")).toHaveCount(0);
    await starter.getByRole("heading", { name: "Plan participant recruitment" }).waitFor();
    await starter.getByRole("spinbutton", { name: "Effect to detect" }).fill("5");
    await starter.getByRole("spinbutton", { name: /^(SD of differences|Standard deviation)$/ }).fill("10");
    await starter.getByRole("button", { name: "Calculate and save plan", exact: true }).click();
    await starter.getByRole("heading", { name: /^Recruit \d+ participants/ }).waitFor();
    await auditPage(starter, "saved plan of a template");
    check(new URL(starter.url()).searchParams.get("tab") === "plan", "a template reaches a saved plan once its blanks are filled in");
    await starter.close();
  },

  tasks: async (context) => {
    const taskStudy = (await api("/studies", { method: "POST", body: JSON.stringify({ name: "Two-task fixture" }) })).id;
    const taskPage = await context.newPage();
    await taskPage.setViewportSize({ width: 390, height: 844 });
    await taskPage.goto(`${base}/studies/${taskStudy}?tab=protocol`);
    await taskPage.getByRole("button", { name: /^(Edit details|Enter protocol details)$/ }).first().click();
    for (const [id, text] of Object.entries({
      "manual-title": "Two-task study", "manual-rq-0": "Does AI change debugging time?",
      "manual-condition-0": "AI-assisted", "manual-condition-1": "Unassisted",
      "manual-participants": "Python developers", "manual-planned": "12",
      "manual-minutes": "45", "manual-task": "Fix the first failing test.",
    })) await taskPage.locator(`#${id}`).fill(text);
    await taskPage.getByRole("checkbox", { name: /^StudyCode in VS Code/ }).check();
    await taskPage.getByRole("checkbox", { name: /^Time to first passing test/ }).check();
    await expect(taskPage.getByRole("button", { name: "Remove task 1", exact: true })).toBeHidden();
    await taskPage.getByRole("button", { name: "Add task", exact: true }).click();
    await taskPage.locator("#manual-task-desc-1").fill("Fix the second failing test.");
    await taskPage.locator("#manual-task-minutes-0").fill("15");
    await taskPage.locator("#manual-task-minutes-1").fill("15");
    await taskPage.getByRole("button", { name: "Add task", exact: true }).click();
    await taskPage.locator("#manual-task-desc-2").fill("Fix the third failing test.");
    await taskPage.locator("#manual-task-minutes-2").fill("10");
    await taskPage.locator("#manual-task-materials-2").fill("fixtures/third-task");
    await taskPage.locator("#manual-task-version-2").fill("commit-a1b2c3");
    const taskSave = taskPage.waitForResponse((response) => response.url().endsWith(`/studies/${taskStudy}/quick-protocol`) && response.request().method() === "POST");
    await taskPage.getByRole("button", { name: "Save draft" }).click();
    const taskPayload = await (await taskSave).json();
    const initialTasks = taskPayload.protocol?.tasks ?? [];
    check(initialTasks.length === 3 && initialTasks[0].minutes === 15 && initialTasks[2].minutes === 10, "manual entry saves an ordered task list with timing");
    check(initialTasks[2].materials === "fixtures/third-task" && initialTasks[2].version === "commit-a1b2c3", "manual entry records task materials and revision");
    await taskPage.getByRole("dialog", { name: "Review protocol" }).getByRole("button", { name: "Close", exact: true }).click();
    await taskPage.getByRole("dialog").waitFor({ state: "hidden" });

    // Reopen the saved draft and exercise editing, reordering and removing an
    // existing task. The ids of the two retained tasks must survive.
    // A phone has no room for the draft beside the chat, so its actions are above it.
    await taskPage.getByRole("button", { name: "Edit details" }).filter({ visible: true }).click();
    await taskPage.getByRole("button", { name: "Move task 3 up" }).waitFor();
    if (values.screenshots) {
      await taskPage.locator("#manual-task").scrollIntoViewIfNeeded();
      await settleVisual(taskPage);
      await taskPage.screenshot({ path: join(values.screenshots, "tasks-editor-mobile.png"), fullPage: true });
      await taskPage.setViewportSize({ width: 1280, height: 800 });
      await settleVisual(taskPage);
      await taskPage.screenshot({ path: join(values.screenshots, "tasks-editor-desktop.png"), fullPage: true });
      await taskPage.setViewportSize({ width: 390, height: 844 });
    }
    await taskPage.getByRole("button", { name: "Move task 3 up" }).click();
    await taskPage.getByRole("button", { name: "Remove task 3" }).click();
    await taskPage.locator("#manual-task").fill("Fix the updated first failing test.");
    const revisedTaskSave = taskPage.waitForResponse((response) => response.url().endsWith(`/studies/${taskStudy}/quick-protocol`) && response.request().method() === "POST");
    await taskPage.getByRole("button", { name: "Save draft" }).click();
    const revisedTasks = (await (await revisedTaskSave).json()).protocol?.tasks ?? [];
    check(revisedTasks.length === 2 && revisedTasks[0].id === initialTasks[0].id && revisedTasks[1].id === initialTasks[2].id, "editing a saved protocol preserves retained task ids and applies the chosen order");
    check(revisedTasks[0].description === "Fix the updated first failing test.", "editing a saved task updates its description");
    check(revisedTasks[1].materials === "fixtures/third-task" && revisedTasks[1].version === "commit-a1b2c3", "reordering tasks preserves each task's materials and revision");
    const taskReview = taskPage.getByRole("dialog", { name: "Review protocol" });
    await taskReview.waitFor();
    const reviewedTasks = taskReview.getByRole("region", { name: "Tasks", exact: true });
    await expect(reviewedTasks).toContainText(/Task 1.*Fix the updated first failing test.*Task 2.*Fix the third failing test.*10 min, Materials: fixtures\/third-task, Version: commit-a1b2c3/);
    await expect(reviewedTasks.getByText("Fix the third failing test")).toHaveCount(1);
    check(true, "the review shows the saved tasks once, with timing and materials");
    if (values.screenshots) {
      await settleVisual(taskPage);
      await taskPage.screenshot({ path: join(values.screenshots, "task-review-mobile.png"), fullPage: true });
      await taskPage.setViewportSize({ width: 1280, height: 800 });
      await settleVisual(taskPage);
      await taskPage.screenshot({ path: join(values.screenshots, "task-review-desktop.png"), fullPage: true });
    }
    await taskPage.close();
  },

  "chat-recovery": async (context) => {
    // Failed transport must leave the message editable, and the next Send must
    // actually retry the same request instead of silently becoming a local turn.
    const chatStudy = (await api("/studies", { method: "POST", body: JSON.stringify({ name: "Chat recovery fixtures" }) })).id;
    const chat = await context.newPage();
    const chatRequests = [];
    const recoveredReply = "Synthetic transport fixture: your research question was received.";
    let chatMode = "offline";
    const chatErrors = {
      validation: { status: 422, detail: [{ loc: ["body", "text"], msg: "Text must contain valid Unicode characters." }], message: "Text must contain valid Unicode characters." },
      forbidden: { status: 403, detail: "Only project contributors can send messages.", message: "Only project contributors can send messages." },
      conflict: { status: 409, detail: "Refresh the conversation and try again.", message: "Refresh the conversation and try again." },
      limited: { status: 429, detail: "Too many requests. Wait a few seconds and try again.", message: "Too many requests. Wait a few seconds and try again." },
    };
    let releasePending;
    const pendingGate = new Promise((resolve) => { releasePending = resolve; });
    let releaseOffline;
    const offlineGate = new Promise((resolve) => { releaseOffline = resolve; });
    await chat.route(new RegExp(`/studies/${chatStudy}/conversation/turns(?:/stream)?$`), async (route) => {
      const request = route.request();
      const body = request.postDataJSON();
      chatRequests.push({ path: new URL(request.url()).pathname, ...body });
      if (chatErrors[chatMode]) {
        const error = chatErrors[chatMode];
        return route.fulfill({ status: error.status, contentType: "application/json", body: JSON.stringify({ detail: error.detail }) });
      }
      if (chatMode === "offline") {
        await offlineGate;
        return route.abort("connectionfailed");
      }
      if (chatMode === "truncated") return route.fulfill({ status: 200, contentType: "text/event-stream", body: 'event: token\ndata: {"text":"Synthetic partial reply"}\n\n' });
      if (chatMode === "pending") {
        await pendingGate;
        return route.abort("aborted").catch(() => {}); // Stop already aborted this request.
      }
      const reply = { researcherTurnId: "fixture-researcher", turnId: "fixture-platform", text: recoveredReply, moves: [], recommendations: [], source: "llm" };
      return route.fulfill({ status: 200, contentType: "text/event-stream", body: `event: token\ndata: ${JSON.stringify({ text: recoveredReply })}\n\nevent: done\ndata: ${JSON.stringify(reply)}\n\n` });
    });
    await chat.route(`${base}/studies/${chatStudy}/conversation`, (route) => route.abort("connectionfailed"), { times: 1 });
    await chat.goto(`${base}/studies/${chatStudy}?tab=protocol`);
    const composer = chat.getByRole("textbox", { name: "Message the design assistant", exact: true });
    const send = chat.getByRole("button", { name: "Send", exact: true });
    const retryLoad = chat.getByRole("button", { name: "Try again", exact: true });
    await retryLoad.waitFor();
    check(await composer.count() === 0, "chat: an unread conversation shows a retry and prevents writes");
    const compiled = chat.waitForResponse((response) => response.url().endsWith(`/studies/${chatStudy}/conversation/compile`));
    await retryLoad.click();
    await compiled;
    check(await send.getAttribute("aria-disabled") === "true", "chat: blank messages cannot be submitted");
    await composer.fill("My existing question");
    await chat.getByRole("button", { name: "Enter protocol details", exact: true }).click();
    await chat.getByRole("dialog").getByRole("button", { name: "Cancel" }).click();
    check(await composer.inputValue() === "My existing question", "chat: opening and cancelling manual entry preserves the draft");
    await composer.fill("");
    const chatText = "Does AI change debugging time?\nDevelopers: naïve, 日本語, العربية 🔬 <script>window.fixtureRan=true</script>";
    await composer.fill(chatText);
    await chat.getByRole("button", { name: "Protocol", exact: true }).click();
    await chat.getByRole("button", { name: "Plan", exact: true }).click();
    await chat.getByRole("button", { name: "Protocol", exact: true }).click();
    await expect(composer).toHaveValue(chatText);
    check(true, "chat: moving between Protocol and Plan preserves unsent multiline text");
    await composer.press("Enter");
    await chat.getByRole("button", { name: "Stop reply", exact: true }).waitFor();
    await expect(composer).toBeFocused();
    releaseOffline();
    await chat.getByRole("region", { name: "Study design chat" }).getByText("The reply was interrupted. Your message is back in the box.", { exact: true }).waitFor();
    await expect(composer).toBeFocused();
    check(await composer.inputValue() === chatText, "chat: a failed stream and fallback restore the complete Unicode message");
    check(chatRequests.length === 2 && chatRequests[0].requestId === chatRequests[1].requestId, "chat: fallback reuses the original request id");
    chatMode = "recovered";
    await send.click();
    await chat.getByText(recoveredReply, { exact: true }).waitFor({ timeout: 2500 }).catch(() => {});
    check(chatRequests.length === 3 && chatRequests[2].requestId === chatRequests[0].requestId, "chat: Send after recovery reaches the server with the same request id");
    check(await chat.getByText(recoveredReply, { exact: true }).count() > 0 && await composer.inputValue() === "", "chat: retry renders the recovered reply and clears the composer");
    check(await chat.evaluate(() => window.fixtureRan !== true && !document.querySelector("#root script")), "chat: user HTML remains text and never executes");
    chatMode = "truncated";
    const interruptedText = "Keep this message when the connection drops during a reply.";
    await composer.fill(interruptedText);
    await send.click();
    await chat.getByRole("region", { name: "Study design chat" }).getByText("The reply was interrupted. Your message is back in the box.", { exact: true }).waitFor();
    check(chatRequests.length === 4 && await composer.inputValue() === interruptedText, "chat: a partial stream restores input without an automatic duplicate POST");
    chatMode = "recovered";
    await send.click();
    await chat.getByRole("button", { name: "Stop reply", exact: true }).waitFor({ state: "hidden" });
    check(chatRequests.length === 5 && chatRequests[4].requestId === chatRequests[3].requestId, "chat: retry after a partial stream preserves request identity");
    chatMode = "pending";
    const stoppedText = "Let me stop this slow reply and edit the research question.";
    await composer.fill(stoppedText);
    const pendingRequest = chat.waitForRequest((request) => request.url().endsWith(`/studies/${chatStudy}/conversation/turns/stream`));
    await send.click();
    await pendingRequest;
    await chat.getByRole("button", { name: "Stop reply", exact: true }).click();
    await chat.getByRole("region", { name: "Study design chat" }).getByText("Stopped. Your message is back in the box.", { exact: true }).waitFor();
    await expect(composer).toBeFocused();
    check(chatRequests.length === 6 && await composer.inputValue() === stoppedText, "chat: Stop restores editable text without a fallback POST");
    releasePending();
    for (const [mode, error] of Object.entries(chatErrors)) {
      chatMode = mode;
      const before = chatRequests.length;
      const text = `Preserve my message after ${mode}: العربية 日本語 🔬`;
      await composer.fill(text);
      const refused = chat.waitForResponse((response) => response.url().endsWith(`/studies/${chatStudy}/conversation/turns/stream`) && response.request().method() === "POST");
      await send.click();
      await refused;
      await expect(composer).toHaveValue(text);
      await chat.getByRole("button", { name: "Stop reply", exact: true }).waitFor({ state: "hidden" });
      check(chatRequests.length === before + 1, `chat: ${error.status} does not cause an automatic duplicate POST`);
      check(await composer.inputValue() === text, `chat: ${error.status} preserves the editable message`);
      check(await chat.getByRole("alert").filter({ hasText: error.message }).isVisible(), `chat: ${error.status} explains the server refusal without calling it offline`);
    }
    chatMode = "recovered";
    const typedMessage = "I accepted: the limitations of this design still matter.";
    await composer.fill(typedMessage);
    await send.click();
    await chat.getByRole("button", { name: "Stop reply", exact: true }).waitFor({ state: "hidden" });
    check(await chat.getByRole("list", { name: "Messages" }).getByText(typedMessage).isVisible(), "chat: a message is shown as it was typed");
    await auditPage(chat, "chat transport recovery");
    await chat.close();
  },

  "chat-streaming": async (context) => {
    // Deliver fragments separately so scrolling and the final handoff are
    // exercised while the reply is actually growing.
    const streamStudy = (await api("/studies", { method: "POST", body: JSON.stringify({ name: "Long reply fixture" }) })).id;
    const streamPage = await context.newPage();
    await streamPage.setViewportSize({ width: 390, height: 720 });
    await streamPage.emulateMedia({ reducedMotion: "reduce" });
    await streamPage.addInitScript(() => {
      const fetchRequest = window.fetch;
      window.fetch = (input, init) => {
        if (!String(input).endsWith("/conversation/turns/stream")) return fetchRequest(input, init);
        return Promise.resolve(new Response(new ReadableStream({
          start(controller) {
            const encoder = new TextEncoder();
            window.pushReplyFrame = (event, data) => controller.enqueue(encoder.encode(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`));
          },
        }), { headers: { "content-type": "text/event-stream" } }));
      };
    });
    await streamPage.goto(`${base}/studies/${streamStudy}?tab=protocol`);
    const welcomeThread = streamPage.getByRole("region", { name: "Conversation", exact: true });
    const welcome = streamPage.getByRole("region", { name: "What would you like to study?", exact: true });
    const welcomeCenter = async () => welcome.evaluate((el) => {
      const region = el.getBoundingClientRect();
      const viewport = el.closest('[aria-label="Conversation"]').getBoundingClientRect();
      return (region.top + region.height / 2 - viewport.top) / viewport.height;
    });
    await expect.poll(welcomeCenter).toBeGreaterThan(0.42);
    await expect.poll(welcomeCenter).toBeLessThan(0.68);
    if (values.screenshots) await streamPage.screenshot({ path: join(values.screenshots, "study-start-mobile.png") });
    await streamPage.setViewportSize({ width: 1280, height: 900 });
    await expect.poll(welcomeCenter).toBeGreaterThan(0.42);
    await expect.poll(welcomeCenter).toBeLessThan(0.68);
    if (values.screenshots) await streamPage.screenshot({ path: join(values.screenshots, "study-start-desktop.png") });
    await streamPage.setViewportSize({ width: 390, height: 720 });
    await streamPage.getByText("Example questions", { exact: true }).click();
    await streamPage.getByRole("button", { name: "Debugging time", exact: true }).click();
    const streamComposer = streamPage.getByRole("textbox", { name: "Message the design assistant" });
    await expect(streamComposer).toHaveValue(/Compare how long debugging takes/);
    await expect(streamComposer).toBeFocused();
    await expect(streamPage.getByRole("button", { name: "Debugging time", exact: true })).toBeHidden();
    await streamComposer.press("Enter");
    const thread = streamPage.getByRole("region", { name: "Conversation", exact: true });
    await expect(thread.getByText("Reading your message…", { exact: true })).toBeVisible();
    const distance = () => thread.evaluate((el) => el.scrollHeight - el.scrollTop - el.clientHeight);
    const push = (text) => streamPage.evaluate((fragment) => window.pushReplyFrame("token", { text: fragment }), text);
    const first = "## Study setup\n- Use matched tasks.\nKeep the same instructions.\n2. Record task time.\n\n" + Array.from({ length: 18 }, (_, index) => `Observation ${index + 1}. Repeat the instructions consistently across the two study conditions.`).join("\n\n");
    await push(first);
    await expect(thread.getByText(/^Observation 18\./)).toBeVisible();
    const replyStart = thread.getByText("Study setup", { exact: true });
    const startOffset = async (locator) => (await locator.boundingBox()).y - (await thread.boundingBox()).y;
    await expect.poll(() => startOffset(replyStart)).toBeGreaterThanOrEqual(0);
    await expect.poll(() => startOffset(replyStart)).toBeLessThan(150);
    await thread.press("Home");
    const latest = streamPage.getByRole("button", { name: "Jump to latest" });
    await expect(latest).toBeVisible();
    await expect.poll(() => thread.evaluate((el) => el.scrollTop)).toBeLessThanOrEqual(24);
    const tail = "\n\nLast fragment with **emphasis**.\n\n" + "x".repeat(500);
    await push(tail);
    await expect(thread.getByText("Last fragment with", { exact: false })).toBeVisible();
    await expect.poll(() => thread.evaluate((el) => el.scrollTop)).toBeLessThanOrEqual(24);
    if (values.screenshots) await streamPage.screenshot({ path: join(values.screenshots, "chat-reading-mobile.png") });
    await latest.click();
    await expect.poll(distance).toBeLessThanOrEqual(2);
    await expect(thread).toBeFocused();
    await streamPage.evaluate((text) => {
      window.pushReplyFrame("done", { researcherTurnId: "stream-user", turnId: "stream-assistant", text, moves: [], recommendations: [], source: "llm" });
    }, first + tail);
    await expect(streamPage.getByRole("button", { name: "Stop reply" })).toBeHidden();
    await expect(thread.getByText("Study setup", { exact: true })).toBeAttached();
    await expect(thread.getByRole("listitem").getByText("Record task time.", { exact: true })).toBeAttached();
    await expect(thread.getByText("Keep the same instructions.", { exact: true })).toBeAttached();
    await expect.poll(distance).toBeLessThanOrEqual(8);
    await expect(thread).toBeFocused();
    check(await thread.evaluate((el) => el.scrollWidth <= el.clientWidth), "chat: streaming preserves reading position and wraps long tokens");

    // A short reply with its question should land at the researcher's message and the
    // reply, even when the stream sends no words before the turn is complete.
    const followUp = "Yes, use a small Python bug fix.";
    await streamComposer.fill(followUp);
    await streamComposer.press("Enter");
    await expect(thread.getByText("Reading your message…", { exact: true })).toBeVisible();
    await streamPage.evaluate(() => {
      window.pushReplyFrame("stage", { text: "planning" });
    });
    await expect(thread.getByText("Working out the plan…", { exact: true })).toBeVisible();
    await streamPage.evaluate(() => {
      window.pushReplyFrame("done", {
        researcherTurnId: "follow-up-user", turnId: "follow-up-assistant", role: "platform",
        text: "Use a matched bug fix in both conditions.",
        questions: [{ ask: "Which outcome matters most?", options: ["Time to first passing test", "Workload"] }],
        moves: [{ moveId: "follow-up-change", kind: "set-plan", target: "plan", proposal: "Tasks: two matched bug fixes", status: "accepted", grounding: [] }],
        recommendations: [], source: "llm",
      });
    });
    const freshReply = thread.getByRole("paragraph").filter({ hasText: "Use a matched bug fix" });
    await expect(freshReply).toBeInViewport();
    await expect(thread.getByText(followUp)).toBeInViewport();
    await expect(thread.getByRole("group", { name: "Answers to: Which outcome matters most?" })).toBeInViewport();
    await expect(thread.getByRole("button", { name: "Undo", exact: true })).toBeInViewport();
    await expect(streamComposer).toBeFocused();
    if (values.screenshots) await streamPage.screenshot({ path: join(values.screenshots, "new-reply-position-390.png") });
    for (const width of [390, 1280]) {
      await streamPage.setViewportSize({ width, height: 800 });
      await settleVisual(streamPage);
      if (values.screenshots) await streamPage.screenshot({ path: join(values.screenshots, `new-reply-start-${width}.png`) });
      await expect(thread.getByText(followUp)).toBeInViewport();
      await expect(freshReply).toBeInViewport();
      check(true, `chat: a new reply remains at its start after resizing to ${width}px`);
    }
    await streamPage.close();
  },

  answers: async (context) => {
    const answerStudy = (await api("/studies", { method: "POST", body: JSON.stringify({ name: "Assistant answers fixture" }) })).id;
    const answers = await context.newPage();
    await answers.setViewportSize({ width: 320, height: 620 });
    await answers.emulateMedia({ reducedMotion: "reduce" });
    const answerPath = `${base}/studies/${answerStudy}`;
    const question = "Which design fits the study?";
    const answer = "Assign different participants to assisted and unassisted debugging conditions, using the same starting code and acceptance tests for both groups.";
    const draftAnswer = "Unsent notes about the participant recruitment window.";
    const firstReply = {
      turnId: "original", role: "platform", text: "Here is a setup option.", moves: [], recommendations: [],
      questions: [{ ask: question, options: [answer, "Use the same participants in both conditions"] }],
    };
    const nextReply = { turnId: "updated", role: "platform", text: "I noted the design.", moves: [], questions: [], recommendations: [], source: "llm" };
    let answerSaved = false;
    const answerRequests = [];
    await answers.route(`${answerPath}/conversation`, (route) => route.fulfill({
      json: { turns: answerSaved ? [firstReply, nextReply] : [firstReply] },
    }));
    await answers.route(`${answerPath}/conversation/turns/stream`, (route) => {
      answerRequests.push(route.request().postDataJSON());
      if (answerRequests.length === 1) return route.fulfill({ status: 503, json: { detail: "The assistant is unavailable. Retry this answer." } });
      answerSaved = true;
      const reply = { researcherTurnId: "answer", ...nextReply };
      return route.fulfill({ contentType: "text/event-stream", body: `event: done\ndata: ${JSON.stringify(reply)}\n\n` });
    });
    await answers.goto(`${answerPath}?tab=protocol`);
    const options = answers.getByRole("group", { name: `Answers to: ${question}` });
    const answerChip = options.getByRole("button", { name: answer, exact: true });
    await expect(answerChip).toBeVisible();
    await answers.reload();
    await expect(answerChip).toBeVisible();
    for (const width of [1280, 320]) {
      await answers.setViewportSize({ width, height: 620 });
      const fits = await answerChip.evaluate((button) => {
        const box = button.getBoundingClientRect();
        const text = document.createRange();
        text.selectNodeContents(button.firstElementChild);
        const lines = [...text.getClientRects()];
        return box.left >= 0 && box.right <= innerWidth
          && lines.every((line) => line.left >= box.left && line.right <= box.right && line.bottom <= box.bottom)
          && (innerWidth > 320 || lines.length > 1);
      });
      check(fits, `the full saved answer fits its button at ${width}px after reload`);
      if (values.screenshots) {
        await options.scrollIntoViewIfNeeded();
        await settleVisual(answers);
        await answers.screenshot({ path: join(values.screenshots, `answer-options-${width}.png`) });
      }
    }
    const draftComposer = answers.getByRole("textbox", { name: "Message the design assistant", exact: true });
    const emptyHeight = await draftComposer.evaluate((element) => element.getBoundingClientRect().height);
    check(emptyHeight <= 44, `an empty mobile composer stays one touch target high (${emptyHeight}px)`);
    await draftComposer.fill(draftAnswer);
    await answerChip.press("Enter");
    await answers.getByRole("alert").filter({ hasText: "The assistant is unavailable." }).waitFor();
    await expect(draftComposer).toHaveValue(draftAnswer);
    await expect(draftComposer).toBeFocused();
    await answerChip.press("Space");
    await expect(answers.getByRole("paragraph").filter({ hasText: "I noted the design." })).toBeVisible();
    await expect(draftComposer).toHaveValue(draftAnswer);
    check(answerRequests.length === 2 && answerRequests.every((request) => request.text === answer && request.requestId === answerRequests[0].requestId), "keyboard answer and retry preserve the unsent draft and send only the selected answer");
    await expect(options).toBeHidden();
    await answers.close();
  },

  "create-study": async (context) => {
    const create = await context.newPage();
    let createRequests = 0;
    let releaseCreate;
    const createGate = new Promise((resolve) => { releaseCreate = resolve; });
    await create.route(`${base}/studies`, async (route) => {
      if (route.request().method() !== "POST") return route.continue();
      createRequests++;
      await createGate;
      return route.fulfill({ status: 503, contentType: "application/json", body: JSON.stringify({ detail: "Synthetic outage: try creating the study again." }) });
    });
    await create.setViewportSize({ width: 360, height: 800 });
    await create.goto(`${base}/home`);
    await create.getByRole("button", { name: "New study", exact: true }).click();
    const studyName = create.getByRole("textbox", { name: "Study name", exact: true });
    const longName = "調査 العربية naïve 🔬 ".repeat(6);
    await studyName.fill(longName);
    const storedName = await studyName.inputValue();
    check(storedName.length <= 80, "new study: long Unicode names respect the stated length limit");
    const creatingRequest = create.waitForRequest((request) => request.url() === `${base}/studies` && request.method() === "POST");
    await studyName.press("Enter");
    await creatingRequest;
    await studyName.press("Enter");
    await studyName.press("Enter");
    check(createRequests === 1, "new study: repeated Enter during creation sends one request");
    releaseCreate();
    await create.getByRole("alert").filter({ hasText: "Synthetic outage" }).waitFor();
    check(await studyName.inputValue() === storedName, "new study: a failed save preserves the name for retry");
    await auditPage(create, "new study creation error");
    await create.close();
  },

  "delete-study": async (context) => {
    const deletable = (await api("/studies", { method: "POST", body: JSON.stringify({ name: "Deletion refresh fixture" }) })).id;
    const deletingPage = await context.newPage();
    await deletingPage.goto(`${base}/home`);
    const deleteButton = deletingPage.getByRole("button", { name: "More for Deletion refresh fixture", exact: true });
    await deleteButton.click();
    await deletingPage.getByRole("menuitem", { name: "Delete study", exact: true }).click();
    await deletingPage.route(`${base}/studies/${deletable}`, (route) => route.fulfill({ status: 403, contentType: "application/json", body: JSON.stringify({ detail: "Delete refused" }) }));
    await deletingPage.getByRole("button", { name: "Delete study", exact: true }).click();
    await deletingPage.getByText("Delete refused", { exact: true }).waitFor();
    check(await deletingPage.locator(`a[href="/studies/${deletable}"]`).count() === 1, "a refused deletion keeps the study in the list");
    await deletingPage.unroute(`${base}/studies/${deletable}`);
    await deletingPage.route(`${base}/studies`, (route) => route.abort("connectionfailed"));
    await deletingPage.getByRole("button", { name: "Delete study", exact: true }).click();
    await deletingPage.getByRole("dialog").waitFor({ state: "hidden" });
    await expect(deleteButton).toHaveCount(0);
    await expect(deletingPage.getByRole("heading", { name: "Studies", exact: true })).toBeFocused();
    check(!(await api("/studies")).some((study) => study.id === deletable), "confirmed deletion removes the study even if refreshing the list fails");
    await deletingPage.close();
  },

  example: async (context) => {
    const seeded = spawnSync("uv", ["run", "python", "-m", "middleware", "seed-example"], {
      cwd: ROOT, encoding: "utf8", env: {
        ...process.env, DATABASE_URL: "", MIDDLEWARE_AUTH: "none", MIDDLEWARE_PROTOCOL: "",
        MIDDLEWARE_WEB: DIST, MIDDLEWARE_DB: join(data, "ui.sqlite3"), MIDDLEWARE_DATA_DIR: data,
        MIDDLEWARE_LITERATURE: "0", MIDDLEWARE_SETTINGS: "",
        LLM_API_KEY: "", LLM_BASE_URL: "",
      },
    });
    if (seeded.status !== 0) throw new Error(`Synthetic example seed failed: ${seeded.stderr}`);
    const example = await context.newPage();
    const examplePath = `${base}/studies/example-copilot-and-bug-fixing-synthetic-data`;
    await example.goto(`${examplePath}?tab=data`);
    await expect(example.getByRole("heading", { name: "Recorded in 23 of 25 sessions" })).toBeVisible();
    await example.setViewportSize({ width: 320, height: 620 });
    const exportPath = `${base}/studies/example-copilot-and-bug-fixing-synthetic-data/data-bundle`;
    const exportFailure = "The data export could not be prepared. Please verify the study configuration and try again.";
    await example.route(exportPath, (route) => route.fulfill({ status: 503, json: { detail: exportFailure } }), { times: 1 });
    const exportMenu = example.getByRole("button", { name: "Export study", exact: true });
    const exportData = example.getByRole("menuitem", { name: /^Data \(\.zip\)/ });
    await exportMenu.press("ArrowDown");
    await exportData.press("Enter");
    const exportAlert = example.getByRole("dialog", { name: "Data (.zip) couldn’t be exported" });
    await expect(exportAlert).toContainText(exportFailure);
    const errorFits = await exportAlert.evaluate((element) =>
      element.scrollWidth <= element.clientWidth && element.getBoundingClientRect().right <= innerWidth,
    );
    const last = await exportMenu.boundingBox();
    check(errorFits && last.x + last.width <= 320, "a failed export shows the whole error without pushing mobile controls offscreen");
    const retriedExport = example.waitForEvent("download");
    await exportAlert.getByRole("button", { name: "Try again" }).click();
    check(await (await retriedExport).failure() === null, "export succeeds on retry after a temporary refusal");
    await expect(exportAlert).toBeHidden();
    await example.setViewportSize({ width: 1280, height: 800 });
    const captureScreens = async (label, target) => {
      if (!values.screenshots) return;
      await example.evaluate(() => { if (document.activeElement instanceof HTMLElement) document.activeElement.blur(); });
      for (const [width, suffix] of [[1280, "desktop"], [390, "mobile"]]) {
        await example.setViewportSize({ width, height: 844 });
        await target.evaluate((element) => element.scrollIntoView({ block: "start" }));
        await example.screenshot({ path: join(values.screenshots, `${label}-${suffix}.png`), fullPage: true });
      }
      await example.setViewportSize({ width: 1280, height: 800 });
    };
    const measurements = example.getByRole("region", { name: "Measurements", exact: true });
    await measurements.getByRole("combobox", { name: "Measure", exact: true }).click();
    await example.getByRole("option", { name: /^Sessions that passed/ }).click();
    const spacing = await measurements.evaluate((element) => {
      const next = [...document.querySelectorAll("h2, h3")].find((heading) => heading.textContent === "Analysis plan");
      return next.getBoundingClientRect().top - element.getBoundingClientRect().bottom;
    });
    check(spacing >= 0 && spacing <= 64, "categorical charts leave no fixed-height blank area before the analysis plan");
    await auditPage(example, "categorical measurements and recorded analysis");
    await captureScreens("measurements", measurements);
    await example.getByRole("button", { name: "Run", exact: true }).click();
    await expect(example.getByRole("heading", { name: "25 of 52 sessions recorded" })).toBeVisible();
    const exampleSessions = example.getByRole("list", { name: "Sessions", exact: true }).getByRole("button");
    await expect(exampleSessions).toHaveCount(52);
    check(await example.getByRole("button", { name: "Create participant links" }).isDisabled(), "nobody can take part in the example, so links are greyed in their usual place");
    await exampleSessions.filter({ hasText: "P01 Session 1" }).click();
    const examplePane = example.getByRole("region", { name: /^P01 / });
    await expect(examplePane.getByRole("img", { name: /^Timeline/ })).toBeVisible();
    await auditPage(example, "populated Run list with a session open");
    await captureScreens("session", examplePane);
    await examplePane.getByRole("button", { name: "All events" }).click();
    await expect(example.getByRole("dialog").getByRole("table")).toBeVisible();
    await auditPage(example, "every event of a session");
    await example.keyboard.press("Escape");
    const search = example.getByRole("searchbox", { name: "Search sessions", exact: true });
    await search.fill("P24");
    await expect(exampleSessions).toHaveCount(2);
    check((await exampleSessions.allTextContents()).every((text) => text.startsWith("P24")), "the search finds one participant among all of them");
    await search.fill("without AI");
    await expect(exampleSessions).toHaveCount(26);
    check(true, "the search takes the conditions as they are written on the page");
    await search.fill("");
    await example.setViewportSize({ width: 360, height: 800 });
    await example.getByRole("button", { name: "Sessions", exact: true }).click();
    await expect(exampleSessions.first()).toBeVisible();
    check(await example.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "on a phone the sessions are listed without sideways scrolling");
    await auditPage(example, "populated Run list on a phone");
    await captureScreens("participant-roster", search);
    await example.getByRole("button", { name: "Protocol", exact: true }).click();
    await example.getByRole("button", { name: "Plan", exact: true }).click();
    await example.getByRole("heading", { name: "Plan participant recruitment", exact: true }).waitFor();
    await example.waitForLoadState("networkidle");
    await auditPage(example, "populated recruitment plan");
    await captureScreens("recruitment-plan", example.getByRole("heading", { name: "Plan participant recruitment", exact: true }));
    await example.close();
  },

  "ring-scanner": async (context) => {
    const bare = (await api("/studies", { method: "POST", body: JSON.stringify({ name: "Focus ring fixture" }) })).id;
    const mutation = await context.newPage();
    await mutation.goto(`${base}/studies/${bare}?tab=protocol`);
    await mutation.waitForLoadState("networkidle");
    const original = await mutation.evaluate(() => {
      const button = [...document.querySelectorAll("button")].find((element) => element.offsetParent !== null);
      const parent = button.parentElement;
      const styles = [button.getAttribute("style"), parent.getAttribute("style")];
      button.dataset.ringMutation = "target";
      parent.dataset.ringMutation = "parent";
      button.style.outline = parent.style.outline = "2px solid red";
      return styles;
    });
    check((await mutation.evaluate(RING_SCAN)).doubles.length > 0, "ring scanner catches an intentional stacked-outline mutation");
    await mutation.evaluate((styles) => {
      for (const [index, name] of ["target", "parent"].entries()) {
        const element = document.querySelector(`[data-ring-mutation="${name}"]`);
        if (styles[index] === null) element.removeAttribute("style");
        else element.setAttribute("style", styles[index]);
        delete element.dataset.ringMutation;
      }
    }, original);
    check((await mutation.evaluate(RING_SCAN)).doubles.length === 0, "ring scanner passes after restoring the mutation");
    await mutation.close();
  },

  between: async (context) => {
    const between = (await api("/studies", { method: "POST", body: JSON.stringify({ name: "Between-subjects planner fixture" }) })).id;
    const betweenDraft = await api(`/studies/${between}/quick-protocol`, {
      method: "POST",
      body: JSON.stringify({
        title: "Between-subjects planner fixture",
        researchQuestions: ["Does access to an AI assistant change debugging time?"],
        design: "between-subjects",
        conditions: ["AI assistant permitted", "No AI assistant"],
        participantDescription: "Early-career Python developers",
        plannedParticipants: 24,
        taskDescription: "Fix a seeded bug in a synthetic Python repository.",
        sessionMinutes: 60,
        measures: ["Time to first passing test"],
        measureIds: ["E1"],
        typedMeasures: true,
        counterbalanced: false,
      }),
    });
    check(betweenDraft.valid, "between-subjects planner fixture compiles through the protocol compiler");
    await api(`/studies/${between}/conversation/approve`, {
      method: "POST",
      body: JSON.stringify({
        compilationId: betweenDraft.compilationId,
        rationale: "Synthetic planner regression fixture",
        approvedBy: "Researcher",
      }),
    });

    const betweenPage = await context.newPage();
    await betweenPage.goto(`${base}/studies/${between}?tab=plan`);
    await betweenPage.getByRole("heading", { name: "Plan participant recruitment" }).waitFor();
    await expect(betweenPage.getByText("Your protocol plans to recruit 24 participants.")).toBeVisible();
    check(true, "before the first calculation the page says what the protocol plans");
    const betweenDistribution = betweenPage.getByRole("combobox", { name: "Distribution", exact: true });
    await betweenPage.getByRole("button", { name: "More…" }).click();
    await betweenDistribution.click();
    const betweenLogNormal = betweenPage.getByRole("option", { name: "Log-normal (completion times)", exact: true });
    const betweenOrdinal = betweenPage.getByRole("option", { name: "Ordinal (Likert ratings)", exact: true });
    check(
      await betweenLogNormal.count() === 1 && await betweenOrdinal.count() === 1,
      "between-subjects rank plans retain log-normal and ordinal assumptions",
    );
    const betweenEffect = betweenPage.getByRole("spinbutton", { name: "Effect to detect" });
    const betweenSpread = betweenPage.getByRole("spinbutton", { name: "Standard deviation" });
    await betweenPage.keyboard.press("Escape");
    await betweenPage.getByRole("button", { name: "Done" }).click();
    await betweenEffect.fill("5");
    await betweenPage.getByRole("button", { name: "More…" }).click();
    await betweenDistribution.click();
    await betweenOrdinal.click();
    await betweenPage.getByRole("button", { name: "Done" }).click();
    await expect(betweenEffect).toHaveValue("");
    await expect(betweenSpread).toHaveValue("1");
    await betweenEffect.fill("0.5");
    const betweenOrdinalPlan = betweenPage.waitForResponse((response) =>
      response.url().endsWith(`/studies/${between}/plan`) && response.request().method() === "POST",
    );
    await betweenPage.getByRole("button", { name: "Calculate and save plan", exact: true }).click();
    check((await betweenOrdinalPlan).status() === 200, "between-subjects rank test saves supported ordinal assumptions");
    await betweenPage.getByRole("heading", { name: /^Recruit \d+ participants/ }).waitFor();
    await betweenPage.getByRole("button", { name: "More…" }).click();
    await betweenDistribution.click();
    await betweenPage.getByRole("option", { name: "Normal", exact: true }).click();
    await betweenPage.getByRole("button", { name: "Done" }).click();
    await expect(betweenEffect).toHaveValue("5");
    check(true, "each scale keeps the numbers typed for it, and takes none from another");
    await betweenPage.getByRole("button", { name: "More…" }).click();
    await betweenDistribution.click();
    await betweenPage.getByRole("option", { name: "Log-normal (completion times)", exact: true }).click();
    await betweenPage.getByRole("button", { name: "Done" }).click();
    await betweenEffect.fill("0.3");
    await betweenSpread.fill("0.5");
    const betweenPlan = betweenPage.waitForResponse((response) =>
      response.url().endsWith(`/studies/${between}/plan`) && response.request().method() === "POST",
    );
    await betweenPage.getByRole("button", { name: "Calculate and save plan", exact: true }).click();
    check((await betweenPlan).status() === 200, "between-subjects log-normal plan saves through the UI");
    await betweenPage.getByRole("heading", { name: /^Recruit \d+ participants/ }).waitFor();
    await betweenPage.close();
  },
};

const chosen = Object.keys(sections).filter((name) => !values.only || values.only.split(",").includes(name));
if (!chosen.length) throw new Error(`No section matches --only ${values.only}. Sections: ${Object.keys(sections).join(", ")}`);
browser = await engine.launch();
const queue = [...chosen];
await Promise.all(Array.from({ length: Math.min(Number(values.jobs), queue.length) }, async () => {
  for (let name = queue.shift(); name; name = queue.shift()) {
    const context = await browser.newContext({ viewport: { width: 1280, height: 800 } });
    context.on("weberror", (event) => check(false, `${name}: uncaught browser error: ${event.error().message}`));
    await context.route("**/*", (route) => {
      if (new URL(route.request().url()).origin !== base) {
        check(false, `${name}: regression build must use the disposable backend`);
        return route.abort();
      }
      return route.continue();
    });
    context.setDefaultTimeout(15_000);
    const started = Date.now();
    try {
      await sections[name](context);
      console.log(`DONE: ${name} (${((Date.now() - started) / 1000).toFixed(1)} s)`);
    } catch (error) {
      check(false, `${name} stopped: ${error.stack}`);
      if (values.screenshots) for (const [index, page] of context.pages().entries()) {
        await page.screenshot({ path: join(values.screenshots, `stopped-${name}-${index}.png`) }).catch(() => {});
      }
    } finally {
      await context.close().catch(() => {});
    }
  }
}));
} finally {
  await browser?.close();
  stop();
  await Promise.race([closed, new Promise((ok) => setTimeout(ok, 1500))]);
  if (server.exitCode === null) stop("SIGKILL");
  await closed;
  rmSync(data, { recursive: true, force: true });
  process.removeListener("exit", onExit);
}
if (values.audit) console.log(`AUDIT_RESULTS ${JSON.stringify(auditResults)}`);
console.log(failures.length ? `\n${failures.length} check(s) failed` : "\nall checks passed");
process.exitCode = failures.length ? 1 : 0;
