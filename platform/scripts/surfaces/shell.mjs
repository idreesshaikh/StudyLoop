/* Frame, studies list, templates, sections and export. */
import { readFileSync } from "node:fs";

export default async function shell({ base, api, study, open, place, check, expect, shot }) {
  const plain = await study("Shell fixture without a protocol");
  const applied = await study("Shell fixture with a protocol", { apply: true });

  await Promise.all([
    (async () => {
      const page = await open(`/studies/${plain}`);
      await page.getByRole("button", { name: "Export study" }).click();
      const item = page.getByRole("menuitem", { name: /Preregistration draft/ });
      await expect(item).toHaveAttribute("aria-disabled", "true");
      await expect(item).toContainText("Available after you apply a protocol");
      check(true, "exports that need a protocol explain themselves instead of failing");
    })(),

    (async () => {
      const page = await open(`/studies/${applied}`);
      const menu = page.getByRole("button", { name: "Export study" });
      const names = [];
      for (let index = 0; index === 0 || index < names.length; index += 1) {
        await menu.click();
        const items = page.getByRole("menuitem");
        await expect(items.first()).toBeVisible();
        if (index === 0) names.push(...await items.evaluateAll((all) => all.map((item) => item.innerText.split("\n")[0].trim())));
        // The replication kit runs the whole analysis before it answers.
        const download = page.waitForEvent("download", { timeout: 60_000 });
        await items.nth(index).click();
        const file = await download;
        const promised = names[index].match(/\((\.[\w.]+)\)$/)?.[1];
        check(await file.failure() === null && Boolean(promised) && /^[a-z0-9]+(-[a-z0-9]+)+\./.test(file.suggestedFilename()) && file.suggestedFilename().endsWith(promised), `${names[index]} downloads a file named after the study, of the type it names`);
        await expect(items.first()).toBeHidden();
        await expect(menu).toBeEnabled();
      }
      check(names.includes("Preregistration draft (.md)"), "the Export menu offers a preregistration draft");
    })(),

    (async () => {
      const page = await open(`/studies/${plain}`);
      const sections = page.getByRole("navigation", { name: "Study sections" });
      const tops = [];
      for (const name of ["Protocol", "Literature", "Plan", "Run", "Data"]) {
        const before = await place(sections.getByRole("button", { name, exact: true }));
        await sections.getByRole("button", { name, exact: true }).click();
        await expect(sections.locator("[aria-current=page]")).toHaveText(name);
        tops.push((await place(sections.getByRole("button", { name, exact: true }))) === before);
      }
      check(tops.every(Boolean), "choosing a section never moves the row of sections");
    })(),

    (async () => {
      const page = await open(`/studies/${applied}`);
      await page.getByRole("button", { name: "Export study" }).click();
      const [download] = await Promise.all([page.waitForEvent("download"), page.getByRole("menuitem", { name: /^Study file/ }).click()]);
      const file = await download.path();
      await page.goto(`${base}/home`);
      await page.getByRole("button", { name: "New study" }).click();
      const dialog = page.getByRole("dialog", { name: "New study" });
      const input = dialog.locator("input[type=file]");
      await input.setInputFiles({ name: "notes.yaml", mimeType: "application/yaml", buffer: Buffer.from("just: notes") });
      const before = await place(dialog);
      await dialog.getByRole("button", { name: "Create study" }).click();
      await expect(dialog.getByRole("alert")).toContainText("This isn’t a StudyLoop study file.");
      check((await place(dialog)) === before, "a refusal in a dialog never moves or resizes it");
      check(true, "a file that isn't a study is refused in the dialog, in words");
      await input.setInputFiles({ name: "a-study.yaml", mimeType: "application/yaml", buffer: readFileSync(file) });
      await expect(dialog.getByRole("alert")).toHaveCount(0);
      await expect(dialog.getByRole("button", { name: "Start from a study file…" })).toBeFocused();
      await dialog.getByRole("textbox", { name: "Study name" }).fill("Our replication");
      await shot(page, "study-file");
      await dialog.getByRole("button", { name: "Create study" }).click();
      await expect(page.getByRole("heading", { level: 1, name: "Our replication" })).toBeVisible();
      await expect(page.getByRole("button", { name: "Review protocol" }).first()).toBeVisible();
      await shot(page, "study-from-file");
      check(true, "an exported study file starts a new study with the same design, ready to review");
    })(),

    (async () => {
      const page = await open();
      await page.route(`${base}/studies`, (route) =>
        route.request().method() === "POST" ? route.fulfill({ status: 503, json: { detail: "The server is busy. Try again in a moment." } }) : route.continue());
      await page.goto(`${base}/repertoire`);
      const rows = page.getByRole("list", { name: "Comparing versions" }).getByRole("listitem");
      const last = await place(rows.last());
      await rows.first().getByRole("button", { name: /^Use this template/ }).click();
      await expect(rows.first().getByRole("alert")).toContainText("The server is busy.");
      check((await place(rows.last())) === last, "a template that can’t be used says why without moving the list");
      await rows.first().getByRole("button", { name: "Two versions", exact: true }).click();
      const measured = page.getByRole("dialog").locator("dt", { hasText: /measure/i });
      await expect(measured).toHaveText(["Main measure", "Other measures"]);
      check(true, "a template’s details name the main measure before the others");
    })(),

    (async () => {
      const page = await open(`/studies/${applied}`);
      await page.getByRole("button", { name: "Run", exact: true }).click();
      await page.getByRole("button", { name: "Data", exact: true }).click();
      await page.goBack();
      await expect(page.locator("[aria-label='Study sections'] [aria-current=page]")).toHaveText("Run");
      check(true, "Back returns to the previous section, not out of the study");
      check(/tab=run/.test(page.url()), "the address calls a section what its tab does");
      for (const [address, name] of [["enrollment", "Run"], ["planning", "Plan"], ["constructor", "Protocol"]]) {
        await page.goto(`${base}/studies/${applied}?tab=${address}`);
        await expect(page.locator("[aria-label='Study sections'] [aria-current=page]")).toHaveText(name);
      }
      check(true, "links made under a section’s former name still open it, and an unknown one opens Protocol");
    })(),

    (async () => {
      const page = await open("/home");
      await page.getByRole("button", { name: "More for Shell fixture with a protocol", exact: true }).click();
      await page.getByRole("menuitem", { name: "Rename study" }).click();
      const field = page.getByRole("textbox", { name: "Study name" });
      await expect(field).toBeFocused();
      const selected = await field.evaluate((el) => el.value.slice(el.selectionStart, el.selectionEnd));
      check(selected === "Shell fixture with a protocol", `the whole old name is selected, so typing replaces it (${selected})`);
      await field.fill("Shell fixture renamed 🧪");
      await field.press("Enter");
      await page.getByRole("link", { name: /Shell fixture renamed 🧪/ }).click();
      await expect(page.getByRole("heading", { level: 1, name: "Shell fixture renamed 🧪" })).toBeVisible();
      const { name } = await api(`/studies/${applied}/summary`);
      check(name === "Shell fixture renamed 🧪", `a study can be renamed in the Studies list (${name})`);
      await page.goto(`${base}/home`);
      await page.getByRole("button", { name: "More for Shell fixture renamed 🧪", exact: true }).click();
      await page.getByRole("menuitem", { name: "Duplicate study" }).click();
      await expect(page.getByRole("heading", { level: 1, name: "Shell fixture renamed 🧪 copy" })).toBeVisible();
      const copy = decodeURIComponent(new URL(page.url()).pathname.split("/")[2]);
      const [old, made] = await Promise.all([applied, copy].map((one) => api(`/studies/${one}/conversation/compile`, { method: "POST" })));
      const ids = ({ protocol }) => [...protocol.measures, ...protocol.conditions].map((one) => one.id ?? one).join();
      check(copy !== applied && made.valid && ids(made) === ids(old), "a study can be duplicated: the same protocol, under another name");
      await api(`/studies/${copy}`, { method: "DELETE" });
      await page.getByRole("link", { name: "Back to studies" }).click();
      await expect(page.getByRole("heading", { level: 1, name: "Studies" })).toBeFocused();
      check(true, "opening another page moves focus to its name");
    })(),

    // Whatever arrives last, nothing already on the page moves to make room for it.
    ...[async () => applied, () => study("Shell fixture with a draft", { fields: {} }), () => study("Shell fixture, empty")].map(async (make) => {
      const [page, id] = await Promise.all([open(), make()]);
      await page.addInitScript(() => {
        window.moved = [];
        new PerformanceObserver((list) => {
          for (const entry of list.getEntries()) {
            for (const { node, previousRect: from, currentRect: to } of entry.sources) {
              const element = node?.nodeType === Node.TEXT_NODE ? node.parentElement : node;
              if (element?.closest("#workspace-content > *, .bar")) window.moved.push(`${element.textContent.trim().slice(0, 40)} ${Math.round(to.x - from.x)},${Math.round(to.y - from.y)}`);
            }
          }
        }).observe({ type: "layout-shift", buffered: true });
      });
      const headings = [];
      for (const section of ["protocol", "literature", "plan", "run", "data"]) {
        const asked = new Set();
        let late = "";
        await page.route((url) => url.href.startsWith(`${base}/`), async (route) => {
          const request = route.request();
          if (request.resourceType() === "fetch") {
            const name = `${request.method()} ${new URL(request.url()).pathname}`;
            asked.add(name);
            if (name === late) await new Promise((ok) => setTimeout(ok, 500));
          }
          await route.continue().catch(() => {});
        });
        const moved = [];
        const visit = async (name) => {
          late = name;
          await page.goto(`${base}/studies/${id}?tab=${section}`);
          await page.waitForTimeout(name ? 900 : 700);
          moved.push(...(await page.evaluate(() => window.moved)).map((what) => `${what} (late: ${name || "nothing"})`));
        };
        await visit("");
        for (const name of [...asked]) await visit(name);
        if (id === applied) headings.push(await page.locator("main .type-title").first().boundingBox().then(({ x, y, height }) => `${x},${y},${height}`));
        check(moved.length === 0, `nothing moves while ${section} loads, whatever comes last${moved.length ? `: ${[...new Set(moved)].slice(0, 6).join("; ")}` : ""}`);
        await page.unrouteAll({ behavior: "ignoreErrors" });
      }
      if (id === applied) check(new Set(headings).size === 1, `every section of a study has its heading in the same place (${headings.join("; ")})`);
    }),

    // A closing dialog, slowed down: the page behind it takes the first press.
    (async () => {
      const page = await open("/home", { reducedMotion: "no-preference" });
      await page.addStyleTag({ content: ":root { --motion-fast: 3s !important; }" });
      await page.getByRole("button", { name: "New study" }).first().click();
      const dialog = page.getByRole("dialog");
      await expect(dialog).toHaveCSS("opacity", "1");
      const link = await page.getByRole("list", { name: "Study results" }).getByRole("link").first().boundingBox();
      await page.keyboard.press("Escape");
      await expect(page.locator(".dialog-scrim[data-ending-style]")).toHaveCount(1);
      await page.mouse.click(link.x + 8, link.y + 8);
      await expect(page.getByRole("navigation", { name: "Study sections" })).toBeVisible();
      check(true, "a press is never lost while a dialog is still closing");
    })(),

    (async () => {
      const page = await open();
      await page.route(`${base}/studies`, (route) => route.fulfill({ status: 502, contentType: "text/html", body: "<h1>Bad Gateway</h1>" }));
      await page.goto(`${base}/home`);
      const alert = page.getByRole("alert");
      await expect(alert).toContainText("Your studies couldn’t be loaded.");
      check(!/Bad Gateway|502/.test(await alert.innerText()), "a failure is a sentence, never a status phrase");
      await page.unroute(`${base}/studies`);
      await page.getByRole("button", { name: "Try again" }).click();
      await expect(page.getByRole("list", { name: "Study results" })).toBeVisible();
      check(true, "the studies list recovers with Try again");
    })(),

    (async () => {
      for (const [width, height] of [[1280, 800], [640, 360], [320, 256]]) {
        const page = await open(`/studies/${applied}?tab=run`, { viewport: { width, height } });
        await expect(page.getByRole("button", { name: /Create (participant )?links/ }).first()).toBeVisible();
        for (const section of ["Protocol", "Literature", "Plan", "Run", "Data"]) {
          await page.getByRole("button", { name: section, exact: true }).click();
          const { root, view } = await page.evaluate(() => ({ root: document.documentElement.scrollHeight, view: innerHeight }));
          check(root <= view + 1, `${section} at ${width}×${height} never lets the window scroll into blank space`);
        }
        await page.getByRole("button", { name: "Export study" }).click();
        await expect(page.locator("[role=menu]:focus, [role=menu] :focus")).toHaveCount(1);
        await page.keyboard.press("End");
        await expect(page.getByRole("menuitem").last()).toBeInViewport({ ratio: 0.9 });
        check(true, `the last export is reachable at ${width}×${height}`);
      }
    })(),

    (async () => {
      const page = await open();
      await page.route("**/PowerPanel*", async (route) => {
        await new Promise((ok) => setTimeout(ok, 1200));
        await route.continue().catch(() => {});
      });
      await page.goto(`${base}/studies/${await study("Quick section switch")}?tab=protocol`);
      const sections = page.getByRole("navigation", { name: "Study sections" });
      await sections.getByRole("button", { name: "Plan" }).click();
      await sections.getByRole("button", { name: "Protocol" }).click();
      await page.waitForTimeout(1600);
      check(await sections.getByRole("button", { name: "Protocol" }).getAttribute("aria-current") === "page" && /tab=protocol/.test(page.url()), "the last section chosen wins, even while an earlier choice is still loading");
      await page.unrouteAll({ behavior: "ignoreErrors" });
    })(),

    (async () => {
      const id = await study("Shell fixture, old name", { apply: true });
      const page = await open(`/studies/${id}?tab=protocol`);
      const heading = (name) => page.getByRole("heading", { level: 1, name, exact: true });
      const openForm = async () => {
        await page.getByRole("button", { name: /^(Edit details|Enter protocol details)$/ }).first().click();
        await page.locator("#manual-title").waitFor();
      };
      const save = async () => {
        await page.getByRole("button", { name: "Save draft" }).click();
        await page.getByRole("dialog", { name: "Review protocol" }).waitFor();
        await page.keyboard.press("Escape");
      };
      await page.goto(`${base}/home`);
      await page.getByRole("button", { name: "More for Shell fixture, old name", exact: true }).click();
      await page.getByRole("menuitem", { name: "Rename study" }).click();
      await page.getByRole("textbox", { name: "Study name" }).fill("Shell fixture, new name");
      await page.keyboard.press("Enter");
      await page.getByRole("link", { name: /Shell fixture, new name/ }).click();
      await expect(heading("Shell fixture, new name")).toBeVisible();
      await openForm();
      await expect(page.locator("#manual-title")).toHaveValue("Shell fixture, new name");
      await page.locator("#manual-planned").fill("16");
      await save();
      check((await api(`/studies/${id}/summary`)).name === "Shell fixture, new name", "saving the protocol form keeps a name given in the Studies list");
      await openForm();
      await page.locator("#manual-title").fill("Shell fixture, form name");
      await save();
      await expect(heading("Shell fixture, form name")).toBeVisible();
      check(true, "a name given in the protocol form reaches the header at once");
    })(),
  ]);
}
