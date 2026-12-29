// Behaviour checks for each screen, one file per screen in scripts/surfaces/,
// run side by side against one disposable backend. Build the platform first,
// or point --base at an app that is already running on disposable data.
//   node scripts/surface-regression.mjs [--only run,plan] [--dist DIR | --base URL] [--screenshots DIR]
import { spawn } from "node:child_process";
import { existsSync, mkdtempSync, readdirSync, rmSync } from "node:fs";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { basename, join, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { parseArgs } from "node:util";
import { chromium, expect as baseExpect } from "@playwright/test";

const ROOT = resolve(import.meta.dirname, "..", "..");
const { values } = parseArgs({
  options: { dist: { type: "string" }, base: { type: "string" }, only: { type: "string" }, screenshots: { type: "string" } },
});
const wanted = values.only?.split(",");
const files = readdirSync(join(import.meta.dirname, "surfaces"))
  .filter((file) => file.endsWith(".mjs") && (!wanted || wanted.includes(basename(file, ".mjs"))))
  .sort();
if (!files.length) throw new Error(`No screen matches --only ${values.only}`);
/* Generous, because one heavy screen can hold up the others on a small machine. */
const PATIENCE = 30_000;
const expect = baseExpect.configure({ timeout: PATIENCE });

async function startServer() {
  const dist = resolve(values.dist ?? process.env.UI_DIST ?? join(ROOT, "platform", "dist"));
  if (!existsSync(join(dist, "index.html"))) {
    console.error(`No built app at ${dist}. Run: npm --prefix platform run build`);
    process.exit(2);
  }
  const port = await new Promise((ok, fail) => {
    const probe = createServer();
    probe.listen(0, "127.0.0.1", () => {
      const { port } = probe.address();
      probe.close(() => ok(port));
    });
    probe.on("error", fail);
  });
  const data = mkdtempSync(join(tmpdir(), "surface-regression-"));
  const server = spawn("uv", ["run", "--no-sync", "python", "-c", `
import os
import uvicorn
from middleware import semantic_scholar
from middleware.app import create_app
from middleware.settings import Settings
def offline(url):
    raise semantic_scholar.SemanticScholarError("No synthetic fixture for this paper", status=404)
semantic_scholar.get_json = offline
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
      MIDDLEWARE_WEB: dist,
      MIDDLEWARE_DB: join(data, "ui.sqlite3"),
      MIDDLEWARE_DATA_DIR: data,
      MIDDLEWARE_LITERATURE: "0",
      MIDDLEWARE_SETTINGS: join(data, "settings.json"),
      LLM_API_KEY: "",
      LLM_BASE_URL: "",
    },
    detached: process.platform !== "win32",
    stdio: "ignore",
  });
  const closed = new Promise((ok) => server.once("close", ok));
  const kill = () => {
    try {
      if (server.pid && process.platform !== "win32") process.kill(-server.pid, "SIGTERM");
      else server.kill("SIGTERM");
    } catch (error) {
      if (error.code !== "ESRCH") throw error;
    }
  };
  process.on("exit", kill);
  return {
    base: `http://127.0.0.1:${port}`,
    stop: async () => {
      kill();
      await closed;
      rmSync(data, { recursive: true, force: true });
    },
  };
}

const server = values.base ? { base: values.base, stop: async () => {} } : await startServer();
const base = server.base;

const api = async (path, init) => {
  const res = await fetch(base + path, { ...init, headers: { "Content-Type": "application/json" } });
  if (!res.ok) throw new Error(`${init?.method ?? "GET"} ${path} -> ${res.status} ${(await res.text()).slice(0, 200)}`);
  return res.status === 204 ? undefined : res.json();
};
/** Where an element is once every opening animation has ended. */
const place = async (locator) => {
  await locator.page().waitForFunction(() => document.getAnimations().every((animation) => animation.playState !== "running" || animation.effect?.getTiming().iterations === Infinity));
  return JSON.stringify(await locator.boundingBox());
};
const post = (path, body) => api(path, { method: "POST", body: JSON.stringify(body) });
/** A study started from a template, as the Templates page does it; `change` edits its protocol first. */
const fromTemplate = async (template, name, change = () => {}) => {
  const { protocol } = (await api("/templates")).find((design) => design.id === template);
  change(protocol);
  return (await post("/studies", { name, protocol })).id;
};

/** A saved draft every screen can start from; pass fields to change it. */
const FIELDS = {
  researchQuestions: ["Does access to an AI assistant change debugging time?"],
  design: "within-subjects",
  conditions: ["Without AI", "With Copilot"],
  controlConditions: ["Without AI"],
  participantDescription: "Early-career Python developers",
  plannedParticipants: 24,
  taskDescription: "Fix a seeded bug in a synthetic Python repository.",
  sessionMinutes: 60,
  measures: ["Time to first passing test"],
  measureIds: ["E1"],
  typedMeasures: true,
  counterbalanced: true,
};

/** Create a study: empty, with a saved draft (`fields`), or with that draft
 * applied (`apply: true`). Returns its id. */
async function study(name, { fields, apply = false } = {}) {
  const { id } = await post("/studies", { name });
  if (fields || apply) {
    const draft = await post(`/studies/${id}/quick-protocol`, { ...FIELDS, title: name, ...fields });
    if (apply)
      await post(`/studies/${id}/conversation/approve`, {
        compilationId: draft.compilationId,
        rationale: "Synthetic regression fixture",
        approvedBy: "Researcher",
      });
  }
  return id;
}

let failed = 0;
let passed = 0;
try {
  for (let i = 0; ; i++) {
    try {
      await api("/health");
      break;
    } catch {
      if (i > 120) throw new Error("backend did not start");
      await new Promise((done) => setTimeout(done, 250));
    }
  }
  const browser = await chromium.launch();
  /* Three screens at a time: more of them starve each other into timeouts. */
  const queue = [...files];
  const each = (work) => Promise.all(Array.from({ length: 3 }, async () => { for (let file; (file = queue.shift()); ) await work(file); }));
  await each(async (file) => {
      const name = basename(file, ".mjs");
      const contexts = [];
      const check = (ok, message) => {
        if (ok) passed += 1;
        else failed += 1;
        console.log(`${ok ? "PASS" : "FAIL"}: ${name}: ${message}`);
      };
      /** A page in its own context, so screens never share storage. */
      const open = async (path, options = {}) => {
        const context = await browser.newContext({ viewport: { width: 1280, height: 800 }, reducedMotion: "reduce", ...options });
        contexts.push(context);
        context.setDefaultTimeout(PATIENCE);
        const page = await context.newPage();
        page.on("pageerror", (error) => check(false, `uncaught error: ${error.message}`));
        if (path) await page.goto(base + path);
        return page;
      };
      /** A picture of the page as it is now, only when --screenshots asks for them. */
      const shot = async (page, picture) => {
        if (values.screenshots) await page.screenshot({ path: join(values.screenshots, `${picture}.png`) });
      };
      try {
        const run = (await import(pathToFileURL(join(import.meta.dirname, "surfaces", file)).href)).default;
        await run({ base, api, post, study, fromTemplate, open, place, check, expect, shot });
      } catch (error) {
        check(false, `stopped early: ${error.message}\n${(error.stack ?? "").split("\n").filter((line) => line.includes("surfaces/")).slice(0, 2).join("\n")}`);
      } finally {
        /* A request still answered by a check when its page closes would end the whole script. */
        const quiet = { behavior: "ignoreErrors" };
        await Promise.all(contexts.map(async (context) => {
          await Promise.all([context, ...context.pages()].map((where) => where.unrouteAll(quiet)));
          await context.close();
        }).map((closing) => closing.catch(() => {})));
      }
  });
  await browser.close();
} finally {
  await server.stop();
}
console.log(`${passed} passed, ${failed} failed`);
process.exitCode = failed ? 1 : 0;
