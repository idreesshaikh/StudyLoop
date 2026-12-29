// Capture the StudyLoop screenshots used in the README and the user guide.
//
// Starts a disposable synthetic demo (studyloop example), opens each screen
// in Chromium in the light theme, and writes <name>.webp files to
// docs/assets/screens/. The demo deletes its data on exit.
//
// Needs the built web app and the platform's Playwright browser:
//   npm --prefix platform run build
//   npm --prefix platform exec playwright install chromium
//   node scripts/docs_screenshots.mjs [name ...]
//
// Pass shot names to capture only those. Every image shows synthetic demo
// data; captions must say so wherever it matters.

import { spawn } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";

const ROOT = resolve(import.meta.dirname, "..");
const OUT = join(ROOT, "docs", "assets", "screens");
const require = createRequire(join(ROOT, "platform", "package.json"));
const { chromium } = require("playwright");

const STUDY = "/studies/example-copilot-and-bug-fixing-synthetic-data";
const VIEWPORT = { width: 1280, height: 800 };
const SCALE = 2;
const QUALITY = 88;

// name: file stem; path: route in the app; prepare: steps before the shot;
// clip: the part to show instead of the whole window.
const QUESTIONNAIRE = {
  format: "studyloop-questionnaire",
  id: "about-the-guide",
  version: "1.0",
  title: "About the guide",
  instructions: "There are no right or wrong answers.",
  language: "en",
  timing: "post-task",
  scoring: "scales",
  items: [
    {
      id: "guide",
      text: "How much do you agree?",
      scale: { min: 1, max: 5, step: 1, lowLabel: "Not at all", highLabel: "Completely" },
      rows: [
        { id: "guide_1", text: "I trusted the guide." },
        { id: "guide_2", text: "The guide was easy to follow." },
        { id: "guide_3", text: "I often lost my place.", reverse: true },
        { id: "guide_4", text: "I would check it against another source.", reverse: true },
      ],
    },
    {
      id: "help",
      text: "What did you use besides the guide?",
      several: true,
      other: true,
      options: [
        { id: "1", text: "A search engine" },
        { id: "2", text: "An AI chat" },
        { id: "3", text: "Nothing else", alone: true },
      ],
    },
  ],
  scales: [
    { id: "trust", label: "Trust", items: ["guide_1", "guide_4"] },
    { id: "ease", label: "Ease", items: ["guide_2", "guide_3"] },
  ],
  translations: {
    de: {
      "/title": "Über die Anleitung",
      "/instructions": "Es gibt keine richtigen oder falschen Antworten.",
      guide: "Wie sehr stimmen Sie zu?",
      "guide/1": "Gar nicht",
      "guide/5": "Völlig",
      guide_1: "Ich habe der Anleitung vertraut.",
      guide_2: "Der Anleitung war leicht zu folgen.",
      guide_3: "Ich habe oft den Faden verloren.",
      guide_4: "Ich würde sie mit einer anderen Quelle vergleichen.",
      help: "Was haben Sie außer der Anleitung benutzt?",
      "help/1": "Eine Suchmaschine",
      "help/2": "Einen KI-Chat",
      "help/3": "Nichts anderes",
    },
  },
};

// One made-up case, before and after an AI's advice.
const GENUINE = [
  { id: "1", text: "Genuine" },
  { id: "2", text: "Made up" },
];
const CASE = {
  format: "studyloop-questionnaire",
  id: "hotel-reviews",
  version: "1.0",
  title: "Hotel reviews",
  language: "en",
  timing: "post-task",
  scoring: "none",
  items: [
    { id: "review_1", text: "Review 1", page: true },
    { id: "words_1", text: "“Breakfast ends at nine, also on Sundays. They made me an omelette at ten past anyway.”", passage: true },
    { id: "alone_1", text: "Is this review genuine or made up?", options: GENUINE },
    { id: "again_1", text: "", page: true, before: "shown" },
    { id: "advice_1", text: "The AI says: made up.", passage: true },
    { id: "why_1", text: "It tells a small story, as many made-up reviews do.", passage: true },
    { id: "final_1", text: "What do you say now?", options: GENUINE },
  ],
};
/** Opens a questionnaire's file in the study's form. */
const openFile = async (page, survey) => {
  await page.getByRole("button", { name: "Edit details" }).click();
  await page.getByLabel("Questionnaire file").setInputFiles({
    name: "questionnaire.json",
    mimeType: "application/json",
    buffer: Buffer.from(JSON.stringify(survey)),
  });
};

const SHOTS = [
  { name: "studies", path: "/home", heading: "Studies" },
  {
    name: "settings",
    path: "/settings",
    heading: "Settings",
    // Only the model: the example keeps no literature library to show.
    clip: { x: 0, y: 0, width: VIEWPORT.width, height: 490 },
  },
  { name: "templates", path: "/repertoire", heading: "Templates" },
  {
    name: "setup",
    path: `${STUDY}?tab=protocol`,
    // As it looks with a model connected. Nothing is sent.
    before: (page) =>
      page.route("**/conversation", async (route) => {
        const answer = await route.fetch();
        await route.fulfill({ response: answer, json: { ...(await answer.json()), assistantAvailable: true } });
      }),
    prepare: async (page) => {
      // Show the latest reply, with what it warns about.
      await page
        .getByRole("region", { name: "Conversation" })
        .evaluate((thread) => thread.scrollTo({ top: thread.scrollHeight }));
      await page.waitForTimeout(300);
    },
  },
  {
    name: "review-draft",
    path: `${STUDY}?tab=protocol`,
    // The example's protocol is applied, so this is a study that starts from a template.
    prepare: async (page) => {
      const id = await page.evaluate(async () => {
        const { protocol } = (await (await fetch("/templates")).json()).find((each) => each.id === "ai-or-not");
        const body = JSON.stringify({ name: "With and without an AI", protocol });
        return (await (await fetch("/studies", { method: "POST", headers: { "Content-Type": "application/json" }, body })).json()).id;
      });
      await page.goto(new URL(`/studies/${id}?tab=protocol`, page.url()).href);
      await page.getByRole("button", { name: "Review protocol" }).click();
    },
    dialog: true,
  },
  {
    name: "questionnaire",
    path: `${STUDY}?tab=protocol`,
    // Made up, in two languages, with one question that depends on another.
    prepare: async (page) => {
      await openFile(page, QUESTIONNAIRE);
      await page.getByText("I trusted the guide.").click();
      await page.waitForTimeout(400);
    },
    dialog: true,
  },
  {
    name: "case",
    path: `${STUDY}?tab=protocol`,
    prepare: async (page) => {
      await openFile(page, CASE);
      await page.getByRole("button", { name: "Try it" }).click();
      await page.getByRole("radio", { name: "Genuine" }).check();
      await page.getByRole("button", { name: "Continue" }).click();
      await page.getByText("What do you say now?").waitFor();
      await page.waitForTimeout(400);
    },
    dialog: true,
  },
  { name: "evidence", path: `${STUDY}?tab=literature`, heading: "Literature" },
  { name: "plan", path: `${STUDY}?tab=plan`, region: "Plan" },
  { name: "run", path: `${STUDY}?tab=run`, region: "Run" },
  { name: "data", path: `${STUDY}?tab=data`, region: "Data" },
];

const only = new Set(process.argv.slice(2));
const unknown = [...only].filter(
  (name) => !SHOTS.some((shot) => shot.name === name),
);
if (unknown.length) {
  console.error(
    `Unknown shot: ${unknown.join(", ")}. Known: ${SHOTS.map((s) => s.name).join(", ")}`,
  );
  process.exit(2);
}
if (!existsSync(join(ROOT, "platform", "dist", "index.html"))) {
  console.error("No built web app. Run: npm --prefix platform run build");
  process.exit(2);
}

const freePort = () =>
  new Promise((ok, fail) => {
    const server = createServer();
    server.listen(0, "127.0.0.1", () => {
      const { port } = server.address();
      server.close(() => ok(port));
    });
    server.on("error", fail);
  });

async function waitForDemo(base, demo) {
  const deadline = Date.now() + 90_000;
  while (Date.now() < deadline) {
    if (demo.exitCode !== null)
      throw new Error("The demo server exited before it was ready.");
    try {
      if ((await fetch(`${base}/studies`)).ok) return;
    } catch {
      // Not listening yet.
    }
    await new Promise((ok) => setTimeout(ok, 500));
  }
  throw new Error("The demo server did not answer within 90 seconds.");
}

async function capture(page, file, clip) {
  // Chromium writes WebP directly, which keeps 2x screenshots small.
  const cdp = await page.context().newCDPSession(page);
  const params = { format: "webp", quality: QUALITY };
  if (clip) params.clip = { ...clip, scale: 1 };
  const { data } = await cdp.send("Page.captureScreenshot", params);
  writeFileSync(file, Buffer.from(data, "base64"));
  await cdp.detach();
}

const port = await freePort();
const base = `http://127.0.0.1:${port}`;
// Nobody's own model or key belongs in a picture.
const own = mkdtempSync(join(tmpdir(), "studyloop-pictures-"));
const env = Object.fromEntries(Object.entries(process.env).filter(([name]) => !/^(LLM|MIDDLEWARE)_/.test(name)));
const demo = spawn(
  "uv",
  ["run", "--no-sync", "studyloop", "example", "--no-browser", "--port", String(port)],
  {
    cwd: ROOT,
    env: { ...env, MIDDLEWARE_SETTINGS: join(own, "settings.json") },
    stdio: ["ignore", "ignore", "pipe"],
  },
);
let demoErrors = "";
demo.stderr.on(
  "data",
  (chunk) => (demoErrors = (demoErrors + chunk).slice(-4000)),
);

let browser;
try {
  await waitForDemo(base, demo);
  mkdirSync(OUT, { recursive: true });
  browser = await chromium.launch();
  // Light theme only: the README and the guide use one image per screen.
  const context = await browser.newContext({
    viewport: VIEWPORT,
    deviceScaleFactor: SCALE,
    reducedMotion: "reduce",
  });
  await context.addInitScript(
    (value) => localStorage.setItem("platform-theme", value),
    "light",
  );
  const page = await context.newPage();

  for (const shot of SHOTS) {
    if (only.size && !only.has(shot.name)) continue;
    await shot.before?.(page);
    await page.goto(base + shot.path, { waitUntil: "networkidle" });
    if (shot.heading) await page.getByRole("heading", { name: shot.heading, exact: true }).first().waitFor();
    if (shot.region) await page.getByRole("region", { name: shot.region, exact: true }).waitFor();
    await page.waitForTimeout(400);
    if (shot.prepare) await shot.prepare(page);
    const file = join(OUT, `${shot.name}.webp`);
    await capture(page, file, shot.clip);
    console.log(`wrote ${file.slice(ROOT.length + 1)}`);
    // Close any dialog the shot opened before the next route.
    if (shot.dialog) await page.keyboard.press("Escape");
  }
  await context.close();
} catch (error) {
  console.error(error.message);
  if (demoErrors) console.error(demoErrors);
  process.exitCode = 1;
} finally {
  await browser?.close();
  // SIGINT lets it delete its temporary data directory.
  demo.kill("SIGINT");
  rmSync(own, { recursive: true, force: true });
}
