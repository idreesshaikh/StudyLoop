/* Builds the demo on the website: the web app and, beside it, the answers its server gives for the example study.
 *
 *   npm run build && node scripts/build-demo.mjs FOLDER
 *
 * It clicks through the example once to save the answers and once more, without the server, to check that none is missing. */
import { spawn, spawnSync } from "node:child_process";
import { copyFileSync, existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import { extname, join, resolve } from "node:path";
import { chromium } from "@playwright/test";

const BASE = "/StudyLoop/demo/";
const STUDY = "example-copilot-and-bug-fixing-synthetic-data";
const PORT = 8190;
const TYPES = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".json": "application/json" };
const platform = resolve(import.meta.dirname, "..");
if (!process.argv[2]) throw new Error("Say which folder the demo goes into");
const out = resolve(process.argv[2]);

/** Opens everything a visitor can look at. */
async function visit(page, home) {
  const waiting = new Set();
  page.on("request", (request) => waiting.add(request));
  for (const over of ["requestfinished", "requestfailed"]) page.on(over, (request) => waiting.delete(request));
  const settled = async () => {
    for (let quiet = 0; quiet < 4; quiet = waiting.size ? 0 : quiet + 1) await page.waitForTimeout(40);
  };
  const open = async (path) => {
    await page.goto(home + path, { waitUntil: "networkidle" });
    await page.locator("h1").first().waitFor({ state: "attached" });
    await settled();
  };
  const each = async (buttons) => {
    await buttons.first().waitFor();
    for (let i = 0; i < (await buttons.count()); i++) {
      await buttons.nth(i).click();
      await settled();
    }
  };
  for (const path of ["home", "repertoire", "settings", `studies/${STUDY}/`]) await open(path);

  await page.getByRole("button", { name: "Export" }).click();
  const files = await page.getByRole("menuitem").count();
  await page.keyboard.press("Escape");
  for (let i = 0; i < files; i++) {
    await page.getByRole("button", { name: "Export" }).click();
    await Promise.all([page.waitForEvent("download"), page.getByRole("menuitem").nth(i).click()]);
  }

  await open(`studies/${STUDY}/?tab=literature`);
  await each(page.getByRole("list", { name: "Study papers" }).getByRole("button"));
  await page.getByRole("radio", { name: /^Related/ }).click();
  await settled();
  await open(`studies/${STUDY}/?tab=plan`);
  await open(`studies/${STUDY}/?tab=run`);
  await each(page.getByRole("list", { name: "Sessions" }).getByRole("button"));

  await open(`studies/${STUDY}/?tab=data`);
  await page.getByRole("button", { name: "Show results" }).click();
  await settled();
  const measure = page.getByRole("combobox", { name: "Measure" });
  await measure.click();
  const measures = await page.getByRole("option").count();
  await page.keyboard.press("Escape");
  for (let i = 0; i < measures; i++) {
    await measure.click();
    await page.getByRole("option").nth(i).click();
    await settled();
  }
}

async function withPage(work) {
  const browser = await chromium.launch();
  try {
    await work(await browser.newPage({ viewport: { width: 1280, height: 860 } }));
  } finally {
    await browser.close();
  }
}

async function save() {
  const server = spawn("uv", ["run", "--no-sync", "studyloop", "example", "--no-browser", "--port", String(PORT)], { cwd: resolve(platform, ".."), stdio: ["ignore", "pipe", "inherit"] });
  try {
    const home = await new Promise((ok, fail) => {
      let said = "";
      server.stdout.on("data", (text) => {
        const address = (said += text).match(/open at (\S+)\n/);
        if (address) ok(`${address[1]}/`);
      });
      server.once("exit", () => fail(new Error("The example study didn’t open")));
    });
    const answers = {};
    const reading = [];
    await withPage(async (page) => {
      page.on("response", (response) => {
        const request = response.request();
        const { pathname, search } = new URL(response.url());
        const asked = `${request.method()} ${pathname}${search}`;
        if (request.resourceType() !== "fetch" || answers[asked]) return;
        const { "content-type": type, "content-disposition": name } = response.headers();
        const file = `${Object.keys(answers).length}.${type.includes("json") ? "json" : "bin"}`;
        answers[asked] = { file, status: response.status(), headers: { "content-type": type, ...(name && { "content-disposition": name }) } };
        reading.push(response.body().then((body) => writeFileSync(join(out, "answers", file), body)));
      });
      await visit(page, home);
      await Promise.all(reading);
    });
    writeFileSync(join(out, "answers", "index.json"), JSON.stringify(answers));
    return Object.keys(answers).length;
  } finally {
    server.kill("SIGINT");
  }
}

async function check() {
  const server = createServer((request, reply) => {
    let file = join(out, decodeURIComponent(new URL(request.url, "http://demo").pathname).replace(BASE, "/"));
    if (existsSync(join(file, "index.html"))) file = join(file, "index.html");
    if (!existsSync(file)) return reply.writeHead(404).end();
    reply.writeHead(200, { "content-type": TYPES[extname(file)] ?? "application/octet-stream" }).end(readFileSync(file));
  });
  await new Promise((ok) => server.listen(0, "127.0.0.1", ok));
  const problems = new Set();
  try {
    await withPage(async (page) => {
      page.on("console", (message) => ["warning", "error"].includes(message.type()) && problems.add(message.text()));
      page.on("pageerror", (error) => problems.add(error.message));
      const home = `http://127.0.0.1:${server.address().port}${BASE}`;
      await page.goto(home);
      await page.getByRole("link", { name: "Install StudyLoop" }).waitFor();
      if (!page.url().includes(STUDY)) problems.add(`The demo opened ${page.url()}`);
      await visit(page, home);
    });
  } finally {
    server.close();
  }
  if (problems.size) throw new Error(`The demo isn’t complete:\n${[...problems].join("\n")}`);
}

const built = spawnSync("npx", ["vite", "build", "--mode", "demo", "--base", BASE, "--outDir", out, "--emptyOutDir", "--logLevel", "warn"], {
  cwd: platform,
  stdio: "inherit",
  env: { ...process.env, VITE_GUIDE: resolve(BASE, "..") + "/", VITE_DEMO_STUDY: STUDY },
});
if (built.status) process.exit(built.status);
mkdirSync(join(out, "answers"));
const saved = await save();
// The website has files and no server, so every address needs its own page.
for (const path of ["home", "repertoire", "settings", `studies/${STUDY}`]) {
  mkdirSync(join(out, path), { recursive: true });
  copyFileSync(join(out, "index.html"), join(out, path, "index.html"));
}
await check();
console.log(`The demo is in ${out}: ${saved} answers, none missing.`);
