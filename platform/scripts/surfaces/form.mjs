/* The protocol form ("Enter protocol details") and the review that applies a draft. */
const TASK = "Fix a seeded bug in a synthetic Python repository.";
const CHANGED = {
  researchQuestions: ["Does access to an AI assistant change debugging time?"],
  design: "within-subjects",
  conditions: ["Without AI", "With Copilot"],
  controlConditions: ["Without AI"],
  participantDescription: "Early-career Python developers",
  plannedParticipants: 40,
  taskDescription: TASK,
  sessionMinutes: 60,
  measures: ["Time to first passing test"],
  measureIds: ["E1"],
  typedMeasures: true,
  counterbalanced: true,
};

export default async function form({ base, post, study, fromTemplate, open, place, check, expect }) {
  const [draft, applied, changed, renamed] = await Promise.all([
    study("Form fixture draft", { fields: {} }),
    study("Form fixture applied", { apply: true }),
    (async () => {
      const id = await study("Form fixture changed", { apply: true });
      await post(`/studies/${id}/quick-protocol`, { ...CHANGED, title: "Form fixture changed" });
      return id;
    })(),
    (async () => {
      const id = await study("Form fixture renamed", { apply: true });
      await post(`/studies/${id}/quick-protocol`, { ...CHANGED, title: "Form fixture renamed", conditions: ["Without AI", "With an assistant"] });
      return id;
    })(),
  ]);
  const setup = (id) => `/studies/${id}?tab=protocol`;
  const dialogOf = (page) => page.getByRole("dialog", { name: "Protocol details" });
  const openForm = async (page, { loaded = true } = {}) => {
    await page.getByRole("button", { name: /^(Edit details|Enter protocol details)$/ }).first().click();
    await dialogOf(page).waitFor();
    if (loaded) await page.locator("#manual-title").waitFor();
  };

  await (async () => {
    const page = await open(setup(await study("Form fixture sections", { fields: {} })));
    await openForm(page);
    /** Presses every name in a dialog's list of sections: each leads to its section, and the list stays put. */
    const walk = async (dialog) => {
      const sections = dialog.getByRole("navigation", { name: "Sections" });
      const names = await sections.getByRole("button").allTextContents();
      const before = await place(sections);
      for (const name of names) {
        await sections.getByRole("button", { name, exact: true }).click();
        await expect(sections.locator("[aria-current]")).toHaveText(name);
        await expect(dialog.getByRole("heading", { name, exact: true })).toBeInViewport();
      }
      return (await place(sections)) === before ? names : [];
    };
    check((await walk(dialogOf(page))).length === 8, "the list of sections leads to each one and never moves");
    await dialogOf(page).getByRole("button", { name: "Cancel" }).click();
    await page.getByRole("button", { name: "Review protocol" }).first().click();
    await page.getByRole("heading", { name: "Other settings" }).waitFor();
    const reviewed = await walk(page.getByRole("dialog", { name: "Review protocol" }));
    check(reviewed[0] === "Threats to validity" && !reviewed.includes("Decisions from the chat") && reviewed.at(-1) === "Other settings", "the review lists its sections the same way, what threatens the study first");
  })();

  const compiled = (id) => post(`/studies/${id}/conversation/compile`, {});
  const rename = async (id, name) => {
    const response = await fetch(`${base}/studies/${id}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name }) });
    if (!response.ok) throw new Error(`rename -> ${response.status}`);
  };
  /** Saves the form and returns the protocol the server now has. */
  const save = async (page, id, button = "Save draft") => {
    const response = page.waitForResponse((r) => r.url().endsWith(`/studies/${id}/quick-protocol`));
    await dialogOf(page).getByRole("button", { name: button, exact: true }).click();
    const saved = await response;
    if (!saved.ok()) throw new Error(`save -> ${saved.status()} ${await saved.text()}`);
    const body = await saved.json();
    await expect(dialogOf(page)).toBeHidden();
    return { ...body, sent: saved.request().postDataJSON() };
  };
  /** Closes the review that follows a save, then opens the form again. */
  const reopen = async (page) => {
    const review = page.getByRole("dialog", { name: "Review protocol" });
    await review.getByRole("button", { name: "Edit details", exact: true }).click();
    await page.locator("#manual-title").waitFor();
  };
  const choose = async (page, field, option) => {
    await page.locator(field).click();
    await page.getByRole("option", { name: option }).click();
  };

  await Promise.all([
    (async () => {
      const page = await open();
      await page.route("**/conversation/compile", (route) => route.fulfill({ status: 500, json: { detail: "Unavailable" } }));
      await page.goto(base + setup(draft));
      await openForm(page, { loaded: false });
      await expect(dialogOf(page).getByText("Your saved draft couldn’t be loaded.", { exact: false })).toBeVisible();
      check((await page.locator("#manual-title").count()) === 0, "a draft that fails to load is never replaced by an empty form");
      let release;
      const gate = new Promise((done) => (release = done));
      await page.unroute("**/conversation/compile");
      await page.route("**/conversation/compile", async (route) => {
        await gate;
        await route.continue();
      });
      await dialogOf(page).getByRole("button", { name: "Try again" }).click();
      await expect(dialogOf(page).getByText("Loading your draft…")).toBeVisible();
      check((await page.locator("#manual-title").count()) === 0, "no empty fields are shown while the saved draft loads");
      release();
      await expect(page.locator("#manual-title")).toHaveValue("Form fixture draft");
      await expect(page.locator("#manual-task")).toHaveValue(TASK);
      check(true, "Try again loads the draft");
    })(),

    // The conversation and its draft appear together, whichever is slower: nothing is drawn twice.
    (async () => {
      const page = await open();
      let release;
      const gate = new Promise((done) => (release = done));
      await page.route("**/conversation/compile", async (route) => {
        await gate;
        await route.continue();
      });
      await page.goto(base + setup(draft));
      await expect(page.getByText("Loading conversation…")).toBeVisible();
      check((await page.getByRole("button", { name: /^(Edit details|Compare methods…|Send)$/ }).count()) === 0, "a page still loading shows no controls that would move");
      release();
      await expect(page.locator("button:visible", { hasText: "Edit details" })).toBeVisible();
    })(),

    (async () => {
      const page = await open();
      let release;
      const gate = new Promise((done) => (release = done));
      await page.route("**/measure-catalog", async (route) => {
        await gate;
        await route.continue();
      });
      await page.goto(base + setup(draft));
      await openForm(page);
      const workload = page.getByRole("checkbox", { name: /^Workload \(raw NASA-TLX\)/ });
      await workload.check();
      const arrived = page.waitForResponse((r) => r.url().endsWith("/measure-catalog"));
      release();
      await arrived;
      await page.waitForTimeout(200);
      await expect(workload).toBeChecked();
      await expect(page.getByRole("checkbox", { name: /^Time to first passing test/ })).toBeChecked();
      check(true, "a measure list that arrives late keeps what was ticked");
      await page.keyboard.press("Escape");
      await expect(page.getByRole("dialog", { name: "Discard changes?" })).toBeVisible();
      check(true, "the late list does not switch off the unsaved-changes question");
    })(),

    (async () => {
      const page = await open(setup(draft));
      await openForm(page);
      const title = page.locator("#manual-title");
      await title.fill("Renamed by keyboard");
      await page.keyboard.press("Escape");
      const confirm = page.getByRole("dialog", { name: "Discard changes?" });
      await expect(confirm.getByRole("button", { name: "Keep editing" })).toBeFocused();
      await page.keyboard.press("Escape");
      await expect(confirm).toBeHidden();
      await expect(dialogOf(page)).toBeVisible();
      await expect(title).toHaveValue("Renamed by keyboard");
      await expect(title).toBeFocused();
      check(true, "a second Escape keeps the work and returns to the field");
      await dialogOf(page).getByRole("button", { name: "Cancel" }).click();
      await confirm.getByRole("button", { name: "Discard changes" }).click();
      await expect(dialogOf(page)).toBeHidden();
      await openForm(page);
      await expect(page.locator("#manual-title")).toHaveValue("Form fixture draft");
      check(true, "only Discard changes throws the work away");
    })(),

    (async () => {
      const page = await open(setup(draft));
      await openForm(page);
      await page.locator("#manual-participants").fill("Kept across a reload");
      await page.reload();
      await openForm(page);
      await expect(dialogOf(page).getByText("Restored the changes you hadn’t saved.")).toBeVisible();
      await expect(page.locator("#manual-participants")).toHaveValue("Kept across a reload");
      check(true, "unsaved work survives a reload");
      await dialogOf(page).getByRole("button", { name: "Start over" }).click();
      await expect(page.locator("#manual-participants")).toHaveValue("Early-career Python developers");
      check(true, "Start over returns to the saved draft");
    })(),

    (async () => {
      const page = await open(setup(draft));
      await openForm(page);
      const dialog = dialogOf(page);
      await dialog.getByRole("button", { name: "Add condition" }).click();
      await expect(page.locator("#manual-condition-2")).toBeFocused();
      await page.locator("#manual-condition-2").fill("Chat only");
      await dialog.getByRole("button", { name: "Remove condition 3" }).click();
      const undo = dialog.getByRole("button", { name: "Undo removing condition 3" });
      await expect(undo).toBeFocused();
      await undo.press("Enter");
      await expect(page.locator("#manual-condition-2")).toHaveValue("Chat only");
      await expect(page.locator("#manual-condition-2")).toBeFocused();
      check(true, "removing a condition can be undone, and focus follows");
      await page.locator("#manual-condition-0").fill("No AI");
      await dialog.getByRole("checkbox", { name: "Participants work without AI" }).nth(2).check();
      const saved = page.waitForRequest((r) => r.url().endsWith(`/studies/${draft}/quick-protocol`));
      await dialog.getByRole("button", { name: "Save draft" }).click();
      const body = (await saved).postDataJSON();
      check(
        JSON.stringify(body.conditions) === JSON.stringify(["No AI", "With Copilot", "Chat only"]) &&
          JSON.stringify(body.conditionsFrom) === JSON.stringify(["Without AI", "With Copilot", null]) &&
          JSON.stringify(body.controlConditions) === JSON.stringify(["No AI", "Chat only"]) &&
          typeof body.baseCompilationId === "string",
        "a save sends each condition with its origin, the conditions without AI, and the draft it started from",
      );
    })(),

    (async () => {
      const page = await open(setup(draft));
      await openForm(page);
      const dialog = dialogOf(page);
      await page.locator("#manual-participants").fill("");
      await page.locator("#manual-minutes").fill("5");
      await dialog.getByRole("button", { name: "Save draft" }).click();
      const summary = dialog.getByRole("group", { name: "2 things to fix before saving" });
      await expect(summary).toBeFocused();
      await page.locator("#manual-participants").fill("Python developers");
      await expect(page.locator("#manual-participants")).not.toHaveAttribute("aria-invalid", "true");
      await expect(dialog.getByRole("group", { name: "1 thing to fix before saving" })).toBeVisible();
      await page.locator("#manual-minutes").fill("60");
      await expect(dialog.getByRole("group", { name: /to fix before saving/ })).toBeHidden();
      check(true, "problems clear as soon as each field is right");
    })(),

    (async () => {
      const page = await open(setup(draft));
      let release;
      const gate = new Promise((done) => (release = done));
      await page.route("**/quick-protocol", async (route) => {
        await gate;
        await route.fulfill({ status: 503, json: { detail: "The server is restarting. Try again in a moment." } });
      });
      await openForm(page);
      const dialog = dialogOf(page);
      await dialog.getByRole("button", { name: "Save draft" }).click();
      await expect(dialog.getByRole("button", { name: "Save draft" })).toHaveAttribute("aria-busy", "true");
      await page.locator("#manual-title").press("End");
      await page.keyboard.type(" changed");
      await expect(page.locator("#manual-title")).toHaveValue("Form fixture draft");
      check(true, "fields are read-only while saving, so nothing typed is silently dropped");
      release();
      await expect(dialog.getByRole("alert")).toHaveText("The server is restarting. Try again in a moment.");
      const near = await dialog.getByRole("alert").evaluate((el) => Boolean(el.closest(".dialog-footer")));
      check(near, "a failed save says so beside the Save button");
    })(),

    // Its own study: another check saves the shared draft study for real, which would make the 409 real too.
    (async () => {
      const page = await open(setup(await study("Form fixture conflict", { fields: {} })));
      await page.route("**/quick-protocol", (route) => route.fulfill({ status: 409, json: { detail: "This draft was replaced after you opened the form." } }), { times: 1 });
      await openForm(page);
      const dialog = dialogOf(page);
      await dialog.getByRole("button", { name: "Save draft" }).click();
      await expect(dialog.getByRole("button", { name: "Load newer draft" })).toBeVisible();
      const replace = dialog.getByRole("button", { name: "Save and replace" });
      await expect(replace).not.toHaveAttribute("aria-busy", "true");
      const resent = page.waitForResponse((r) => r.url().endsWith("/quick-protocol"));
      await replace.click();
      check((await resent).ok(), "after a conflict the researcher can load the newer draft or save over it on purpose");
    })(),

    (async () => {
      const page = await open(setup(changed));
      await page.locator("button:visible", { hasText: "Review protocol" }).first().click();
      const review = page.getByRole("dialog", { name: "Review protocol" });
      await expect(review.getByText("Changed since it was applied.", { exact: false })).toBeVisible();
      await expect(review.getByRole("heading", { name: "What changes" })).toBeVisible();
      await expect(review.getByText("Participants: 24 → 40")).toBeVisible();
      await expect(review.getByText("Participants you already added keep the version they were added with.", { exact: false })).toBeVisible();
      check((await review.getByRole("listitem").filter({ hasText: /^Research question/ }).count()) === 0, "what changes lists real differences only");
    })(),

    // A condition renamed in place is one change, not a removal and an addition.
    (async () => {
      const page = await open(setup(renamed));
      await page.locator("button:visible", { hasText: "Review protocol" }).first().click();
      const review = page.getByRole("dialog", { name: "Review protocol" });
      await expect(review.getByText("Condition renamed: With Copilot → With an assistant")).toBeVisible();
      check(
        (await review.getByText(/^Condition (added|removed)/).count()) === 0 && (await review.getByText("AI rules changed").count()) === 0,
        "a renamed condition reads as renamed in what changes",
      );
    })(),

    // With its usual motion: the page behind must stay dimmed while one dialog takes the place of the other.
    (async () => {
      const page = await open(setup(await study("Form fixture motion", { fields: {} })), { reducedMotion: "no-preference" });
      await page.locator("button:visible", { hasText: "Review protocol" }).first().click();
      const review = page.getByRole("dialog", { name: "Review protocol" });
      await expect(review).toHaveCSS("opacity", "1");
      const dimmed = () => page.evaluate(() => {
        window.dims = [];
        const until = performance.now() + 1500;
        const look = () => {
          const shown = [...document.querySelectorAll(".dialog-scrim")].map((el) => getComputedStyle(el)).filter((css) => css.visibility === "visible");
          window.dims.push(shown.reduce((sum, css) => sum + Number(css.opacity), 0));
          if (performance.now() < until || window.dims.length <= 20) requestAnimationFrame(look); // a slow computer draws few in that time
        };
        look();
      });
      const steady = async () => { await page.waitForFunction(() => performance.now() > 0 && window.dims.length > 20); await page.waitForTimeout(500); return page.evaluate(() => window.dims.every((dim) => dim === 1)); };
      await dimmed();
      await review.getByRole("button", { name: "Edit details" }).click();
      const form = page.getByRole("dialog", { name: "Protocol details" });
      await expect(form).toBeVisible();
      check(await steady(), "Edit details takes the review’s place without the page flashing between them");
      await page.locator("#manual-title").fill("A new name for the study");
      await dimmed();
      await form.getByRole("button", { name: "Save draft" }).click();
      await expect(review).toBeVisible();
      check(await steady(), "the review takes the form’s place in the same way after saving");
    })(),

    (async () => {
      const page = await open(setup(applied));
      await expect(page.getByRole("link", { name: "Plan recruitment" })).toBeVisible();
      check((await page.getByRole("button", { name: "Review protocol" }).count()) === 0, "an applied, unchanged protocol is not offered for applying again");
    })(),

    (async () => {
      const page = await open();
      await page.route("**/conversation/compile", async (route) => {
        try {
          const response = await route.fetch();
          const json = await response.json();
          json.protocol.tasks = [{ id: "task-a", title: "Coding task A", description: "Define and pilot task materials before recruitment." }];
          json.unwritten = [json.protocol.tasks[0].description];
          delete json.protocol.participants.description;
          await route.fulfill({ response, json });
        } catch {
          // The page closed while this request was in flight.
        }
      });
      await page.goto(base + setup(draft));
      await page.locator("button:visible", { hasText: "Review protocol" }).first().click();
      const review = page.getByRole("dialog", { name: "Review protocol" });
      await expect(review.getByText("2 things to fill in before applying")).toBeVisible();
      await expect(review.getByRole("button", { name: "Apply protocol" })).toHaveAttribute("aria-disabled", "true");
      await review.getByRole("button", { name: /^Fix: The task/ }).click();
      await expect(page.locator("#manual-task")).toBeFocused();
      check(true, "a template’s own text blocks applying and each can be fixed from the review");
      await page.unrouteAll({ behavior: "ignoreErrors" });
    })(),

    (async () => {
      const id = await fromTemplate("before-after", "Form fixture before and after");
      const page = await open(setup(id));
      await openForm(page);
      await expect(page.locator("#manual-order")).toHaveText(/Same for everyone/);
      const saved = await save(page, id);
      check(saved.protocol.participants.counterbalanced === false, "a before-and-after study keeps its fixed order");
      await reopen(page);
      await choose(page, "#manual-order", /Balanced/);
      const balanced = await save(page, id);
      check(balanced.protocol.participants.counterbalanced === true, "the order of conditions can be changed");
      await reopen(page);
      await choose(page, "#manual-design", /Between-subjects/);
      await expect(page.locator("#manual-order")).toHaveCount(0);
      const between = await save(page, id);
      check(
        between.valid && between.protocol.participants.design === "between-subjects" && !JSON.stringify(between.protocol.analysisPlan).includes("paired"),
        "a saved study follows a new design, and no paired test stays behind",
      );
    })(),

    (async () => {
      const id = await fromTemplate("two-factors", "Form fixture two factors");
      const page = await open(setup(id));
      await openForm(page);
      const level = (i) => page.locator(`#manual-level-${i}`);
      await expect(level(1)).toHaveValue("Layout B");
      check((await page.locator("[id^=manual-condition-], #manual-add-condition").count()) === 0, "two factors are asked for by their levels, not as four conditions");
      const stood = await place(page.locator("#manual-design"));
      await level(1).fill("");
      await page.getByRole("button", { name: "Save draft" }).click();
      await expect(page.locator("#manual-level-1-error")).toBeVisible();
      await level(1).fill("Layout C");
      await choose(page, "#manual-design", /Within-subjects/);
      await expect(page.locator("#manual-condition-2")).toHaveValue("Layout C + Short page");
      check((await place(page.locator("#manual-design"))) === stood, "going from two factors to single conditions leaves the design where it is");
      await choose(page, "#manual-design", /^Two factors/);
      await expect(level(1)).toHaveValue("Layout C");
      const saved = await save(page, id);
      check(saved.valid && saved.protocol.factors[0][1] === "Layout C" && saved.protocol.conditions[3] === "Layout C + Long page", "two factors come back as they were left, and their combinations are the conditions");
    })(),

    (async () => {
      const id = await fromTemplate("two-versions", "Form fixture main measure");
      const page = await open(setup(id));
      await openForm(page);
      const main = page.locator("#manual-main-measure");
      await expect(main).toHaveText(/Time on task/);
      await main.scrollIntoViewIfNeeded();
      const stood = await place(main);
      await choose(page, "#manual-main-measure", /Usability/);
      check((await place(main)) === stood, "choosing the main measure moves nothing");
      let saved = await save(page, id);
      check(saved.protocol.mainMeasure === "S9" && saved.protocol.measures[0].id === "S9", "the main measure is saved and comes first");
      await reopen(page);
      await page.getByRole("checkbox", { name: "Usability" }).uncheck();
      await expect(main).toBeDisabled();
      await page.locator("#manual-results").fill("Errors");
      await expect(main).toHaveText(/Time on task/);
      await choose(page, "#manual-main-measure", /Errors/);
      saved = await save(page, id);
      check(saved.valid && saved.protocol.mainMeasure === "results-errors", "a result the researcher enters can be the main measure");
    })(),

    (async () => {
      const id = await fromTemplate("one-version", "Form fixture one condition");
      const page = await open(setup(id));
      await openForm(page);
      await expect(page.locator("#manual-condition-0")).toHaveValue("Current version");
      check((await page.locator("#manual-condition-1").count()) === 0, "a one-condition study is not asked for a second condition");
      const order = page.locator("#manual-task-order");
      await expect(order).toHaveText(/Same for everyone/);
      const saved = await save(page, id);
      check(saved.valid && saved.protocol.conditions.length === 1, "a one-condition study can be saved");
      check(saved.protocol.participants.design === "between-subjects" && saved.protocol.participants.counterbalanced === false, "everyone then does every task, in the listed order");
      await reopen(page);
      await choose(page, "#manual-task-order", /Balanced/);
      check((await save(page, id)).protocol.participants.counterbalanced === true, "the order of tasks can be balanced");
      await reopen(page);
      await expect(order).toHaveText(/Balanced/);
      await choose(page, "#manual-each", /1 task/);
      await expect(order).toHaveCount(0);
    })(),

    (async () => {
      const id = await fromTemplate("one-version", "Form fixture correlational");
      const page = await open(setup(id));
      await openForm(page);
      await expect(page.locator("#manual-main-measure")).toHaveCount(0);
      await choose(page, "#manual-design", /Correlational/);
      const main = page.locator("#manual-main-measure");
      await expect(main).toBeVisible();
      check((await page.locator("#manual-condition-1").count()) === 0, "relating measures asks for no second condition");
      await page.locator("#manual-results").fill("Facts found");
      await choose(page, "#manual-main-measure", /Facts found/);
      const saved = await save(page, id);
      const recipes = saved.protocol.analysisPlan.flatMap((entry) => entry.recipes);
      check(saved.valid && saved.protocol.mainMeasure === "results-facts_found" && recipes.includes("correlation"), "measures of one condition can be related to a main one");
      await expect(page.getByRole("dialog", { name: "Review protocol" }).getByText(/^Correlational/).first()).toBeVisible();
      await reopen(page);
      await expect(page.locator("#manual-design")).toHaveText(/Correlational/);
      await expect(main).toHaveText(/Facts found/);
      await choose(page, "#manual-design", /Within-subjects/);
      await page.locator("#manual-condition-1").fill("New version");
      const compared = await save(page, id);
      check(compared.protocol.conditions.length === 2 && !JSON.stringify(compared.protocol.analysisPlan).includes("correlation"), "comparing two conditions again drops the relations");
    })(),

    // A slow computer draws late; the form must not take the focus back from someone already typing.
    (async () => {
      const page = await open(null);
      await page.addInitScript(() => {
        const draw = window.requestAnimationFrame.bind(window);
        window.requestAnimationFrame = (callback) => draw(() => setTimeout(() => callback(performance.now()), 300));
      });
      await page.goto(base + setup(draft));
      await openForm(page);
      await page.locator("#manual-planned").click();
      await page.waitForTimeout(500);
      await expect(page.locator("#manual-planned")).toBeFocused();
      check(true, "the opening form never takes the focus from a field someone has moved to");
    })(),

    // The draft names its measures in its own words until the list of measures arrives.
    (async () => {
      const id = await fromTemplate("two-versions-groups", "Form fixture early save");
      const page = await open();
      let release;
      const gate = new Promise((done) => (release = done));
      await page.route("**/measure-catalog", async (route) => {
        await gate;
        await route.continue();
      });
      await page.goto(base + setup(id));
      await openForm(page);
      const response = page.waitForResponse((r) => r.url().endsWith(`/studies/${id}/quick-protocol`));
      const button = dialogOf(page).getByRole("button", { name: "Save draft", exact: true });
      await button.click();
      await expect(button).toHaveAttribute("aria-busy", "true");
      release();
      check((await response).ok(), "a save pressed before the measures have loaded waits for them, then saves");
    })(),

    (async () => {
      const id = await fromTemplate("with-and-without-ai", "Form fixture questions", (protocol) => {
        protocol.researchQuestions.push({ id: "RQ-2", text: "Does reported workload differ?" });
        protocol.analysisPlan = [{ rq: "RQ-1", recipes: ["paired-nonparametric"] }, { rq: "RQ-2", recipes: ["typed-measures"] }];
      });
      const analyses = ({ analysisPlan }) => analysisPlan.map(({ rq, recipes }) => `${rq}: ${recipes}`).join("; ");
      const before = analyses((await compiled(id)).protocol);
      const page = await open(setup(id));
      await openForm(page);
      await page.locator("#manual-rq-1").fill("How much does reported workload differ between the groups?");
      const saved = await save(page, id);
      check(before.includes("RQ-2") && analyses(saved.protocol) === before, "rewording a research question keeps its analysis");
      check(!("aiAccess" in saved.protocol), "AI rules nobody touched write nothing");
    })(),

    (async () => {
      const id = await study("Form fixture old name", { fields: {} });
      const page = await open(setup(id));
      await rename(id, "Form fixture new name");
      await openForm(page);
      await expect(page.locator("#manual-title")).toHaveValue("Form fixture new name");
      await page.locator("#manual-planned").fill("30");
      await rename(id, "Form fixture newest name");
      await page.reload();
      await openForm(page);
      await expect(page.locator("#manual-planned")).toHaveValue("30");
      await expect(page.locator("#manual-title")).toHaveValue("Form fixture newest name");
      const saved = await save(page, id);
      check(saved.sent.title === "Form fixture newest name", "saving other changes never undoes a rename made elsewhere");
    })(),

    (async () => {
      const id = await study("Form fixture conflict", {
        fields: {
          taskEdits: [
            { title: "First", description: "Fix the first seeded bug.", minutes: 10 },
            { title: "Second", description: "Fix the second seeded bug.", minutes: 10 },
          ],
        },
      });
      const page = await open(setup(id));
      await openForm(page);
      await page.locator("#manual-participants").fill("Typed before the conflict");
      const { protocol } = await compiled(id);
      // A co-researcher renames a condition, drops a task and swaps the measure.
      await post(`/studies/${id}/quick-protocol`, {
        ...CHANGED,
        title: "Form fixture conflict, newer",
        conditions: ["No AI", "With Copilot"],
        conditionsFrom: protocol.conditions,
        controlConditions: ["No AI"],
        taskEdits: [{ id: protocol.tasks[0].id, title: "First", description: "Fix the first seeded bug.", minutes: 10 }],
        measures: ["overall workload"],
        measureIds: ["S8"],
      });
      const dialog = dialogOf(page);
      await dialog.getByRole("button", { name: "Save draft" }).click();
      await expect(dialog.getByRole("button", { name: "Load newer draft" })).toBeVisible();
      // The same unsaved form, restored after a reload, meets the same conflict.
      await page.reload();
      await openForm(page);
      await dialog.getByRole("button", { name: "Save draft" }).click();
      await expect(dialog.getByRole("button", { name: "Save and replace" })).not.toHaveAttribute("aria-busy", "true");
      const saved = await save(page, id, "Save and replace");
      check(
        saved.protocol.participants.description === "Typed before the conflict" && saved.protocol.conditions[0] === "Without AI" && saved.protocol.tasks.length === 2,
        "Save and replace works after a co-researcher renamed a condition and removed a task",
      );
      check(saved.sent.conditionsFrom[0] === "No AI", "a condition renamed elsewhere is recognised, so its tasks stay with it");
    })(),

    (async () => {
      const names = ["No AI", "Chat only", "Agent"];
      const id = await study("Form fixture two renames", { fields: { conditions: names, controlConditions: ["No AI"] } });
      const page = await open(setup(id));
      await openForm(page);
      const dialog = dialogOf(page);
      await dialog.getByRole("button", { name: "Remove condition 1" }).click();
      // A co-researcher renames the study, the removed condition and another one.
      await post(`/studies/${id}/quick-protocol`, {
        ...CHANGED,
        title: "Form fixture two renames, newer",
        conditions: ["Without help", "Chat", "Agent"],
        conditionsFrom: names,
        controlConditions: ["Without help"],
      });
      await dialog.getByRole("button", { name: "Save draft" }).click();
      await expect(dialog.getByRole("button", { name: "Save and replace" })).not.toHaveAttribute("aria-busy", "true");
      const saved = await save(page, id, "Save and replace");
      check(
        JSON.stringify(saved.sent.conditionsFrom) === JSON.stringify(["Chat", "Agent"]),
        "a kept condition never takes over the one that was removed, even when both were renamed elsewhere",
      );
      check(saved.sent.title === "Form fixture two renames, newer", "Save and replace keeps the study's newer name");
    })(),

    (async () => {
      const id = await study("Form fixture loads newer", { fields: {} });
      const page = await open(setup(id));
      await openForm(page);
      await post(`/studies/${id}/quick-protocol`, { ...CHANGED, title: "Form fixture renamed by a colleague" });
      const dialog = dialogOf(page);
      await page.locator("#manual-planned").fill("36");
      await dialog.getByRole("button", { name: "Save draft" }).click();
      await dialog.getByRole("button", { name: "Load newer draft" }).click();
      await expect(page.locator("#manual-planned")).toHaveValue("40");
      await expect(page.locator("#manual-title")).toHaveValue("Form fixture renamed by a colleague");
      check(true, "Load newer draft also shows the study’s newer name");
    })(),

    (async () => {
      const id = await study("Form fixture AI rules", { fields: {} });
      const page = await open(setup(id));
      await openForm(page);
      const dialog = dialogOf(page);
      const rules = dialog.getByRole("checkbox", { name: "This study has rules for AI use" });
      const without = dialog.getByRole("group", { name: "Without AI" });
      const withAi = dialog.getByRole("group", { name: "With Copilot" });
      const kept = dialog.getByRole("group", { name: "How the rules are kept" });
      const checked = dialog.getByRole("group", { name: "How they are checked" });
      await expect(without.getByLabel("AI tools they may use")).toBeDisabled();
      // From the section's heading: the measures above it can still be loading.
      const down = (item) => item.evaluate((el) => Math.round(el.getBoundingClientRect().top - document.getElementById("manual-h-rules").getBoundingClientRect().top));
      const more = dialog.getByRole("button", { name: "Say how they are kept and checked…" });
      const place = await down(more);
      await without.getByRole("checkbox", { name: "Participants work without AI" }).uncheck();
      await expect(without.getByLabel("AI tools they may use")).toBeEnabled();
      await without.getByRole("checkbox", { name: "Participants work without AI" }).check();
      check((await down(more)) === place, "a condition without AI is not asked which AI tools it allows, and ticking it moves nothing");
      await withAi.getByLabel("AI tools they may use").fill("GitHub Copilot\nChatGPT");
      await more.click();
      await expect(more).toHaveCount(0);
      check((await down(kept)) === place, "how the rules are kept and checked is asked when the researcher wants to say it");
      await kept.getByRole("checkbox", { name: "Participants are told the rule" }).check();
      const sensitivity = dialog.getByRole("checkbox", { name: "Also analyse everyone in the condition they were given" });
      await expect(sensitivity).toBeDisabled();
      const before = await down(sensitivity);
      await page.locator("#manual-ai-deviation").click();
      await page.getByRole("option", { name: "Leave their data out" }).click();
      await sensitivity.check();
      check((await down(sensitivity)) === before, "keeping data in its condition asks for no sensitivity analysis, and changing that moves nothing");
      const planned = await save(page, id);
      check(planned.protocol.aiAccess.deviationStrategy === "exclusion" && planned.protocol.aiAccess.sensitivityAnalysis === true, "a planned sensitivity analysis is saved beside the deviation it checks");
      check(planned.protocol.aiAccess.conditions["Without AI"].verification.join() === "none", "rules that nothing checks are saved as exactly that");
      await reopen(page);
      await expect(sensitivity).toBeChecked();
      await checked.getByRole("checkbox", { name: "Participants are asked" }).check();
      await page.locator("#manual-ai-deviation").click();
      // The list opens on the chosen option, with the first one above the dialog's edge: pick it by keyboard.
      await expect(page.getByRole("option", { name: "Leave their data out" })).toBeFocused();
      await page.keyboard.press("ArrowUp");
      await page.keyboard.press("Enter");
      await expect(page.locator("#manual-ai-deviation")).toContainText("Keep their data");
      await expect(sensitivity).toBeDisabled();
      await expect(sensitivity).not.toBeChecked();
      const saved = await save(page, id);
      check(
        JSON.stringify(saved.protocol.aiAccess) ===
          JSON.stringify({
            conditions: {
              "Without AI": { aiAllowed: false, enforcement: ["instruction"], verification: ["self-report"] },
              "With Copilot": { aiAllowed: true, allowedTools: ["GitHub Copilot", "ChatGPT"], enforcement: ["instruction"], verification: ["self-report"] },
            },
            deviationStrategy: "itt",
          }),
        "how AI rules are kept and checked is said once and saved for every condition",
      );
      await reopen(page);
      await page.locator("#manual-condition-0").fill("No AI");
      await dialog.getByRole("button", { name: "Add condition" }).click();
      await page.locator("#manual-condition-2").fill("Chat only");
      await expect(checked.getByRole("checkbox", { name: "Participants are asked" })).toBeChecked();
      await expect(withAi.getByLabel("AI tools they may use")).toHaveValue("GitHub Copilot\nChatGPT");
      const again = (await save(page, id)).protocol.aiAccess.conditions;
      check(again["No AI"].aiAllowed === false && again["Chat only"].verification.join() === "self-report", "AI rules follow a renamed condition and cover an added one");

      // A protocol from elsewhere can keep its rules differently in each condition.
      const differs = await study("Form fixture AI rules that differ", {
        fields: {
          aiAccess: {
            conditions: {
              "Without AI": { allowedTools: [], enforcement: ["locked-environment"], verification: ["screen-recording"] },
              "With Copilot": { allowedTools: [], enforcement: ["none"], verification: ["screen-recording"] },
            },
            deviationStrategy: "itt",
          },
        },
      });
      await page.goto(base + setup(differs));
      await openForm(page);
      const blocks = kept.getByRole("checkbox", { name: "The computer blocks other tools" });
      check(await blocks.evaluate((el) => el.indeterminate && !el.checked), "a rule only some conditions have shows as partly set");
      await page.locator("#manual-planned").fill("26");
      const same = (await save(page, differs)).protocol.aiAccess.conditions;
      check(same["Without AI"].enforcement.join() === "locked-environment" && same["With Copilot"].enforcement.join() === "none", "and stays as it was when nobody touches it");
      await reopen(page);
      await rules.uncheck();
      await expect(kept).toHaveCount(0);
      const cleared = (await save(page, differs)).protocol;
      check(!("aiAccess" in cleared) && !("controlConditions" in cleared), "a study without rules for AI use saves none");
      await reopen(page);
      await expect(rules).not.toBeChecked();
      const index = dialog.getByRole("navigation", { name: "Sections" });
      await dialog.getByRole("checkbox", { name: "Time on task" }).waitFor(); // the list of measures makes the form longer
      await dialog.locator(".form-body").evaluate((el) => el.scrollTo(0, el.scrollHeight));
      await expect(index.locator("[aria-current]")).toHaveText("AI rules");
      check(true, "at the end of the form the list of sections marks the last one, however short it is");
    })(),

    (async () => {
      const id = await study("Form fixture questionnaires", { fields: {} });
      const page = await open(setup(id));
      await openForm(page);
      const dialog = dialogOf(page);
      const measures = dialog.locator("#manual-outcomes");
      const asked = dialog.getByRole("region", { name: "Questionnaires" });
      const review = page.getByRole("dialog", { name: "Review protocol" });
      const surveys = ({ protocol }) => protocol.instruments.surveys ?? [];
      for (const box of await measures.getByRole("checkbox", { checked: true }).all()) await box.uncheck();
      await dialog.getByRole("button", { name: "Save draft" }).click();
      await expect(dialog.getByText("Choose at least one measure, or write a result that you enter.").first()).toBeVisible();
      await expect(asked.getByRole("button", { name: /^Edit / })).toHaveCount(0);
      const studyCode = dialog.getByRole("checkbox", { name: /^StudyCode(?!’)/ });
      await dialog.getByRole("checkbox", { name: /^Screen/ }).check();
      await studyCode.uncheck();

      /* One of the study's own, written here. */
      await asked.getByRole("button", { name: "New questionnaire…" }).click();
      const editor = page.locator("dialog.qe");
      const add = editor.getByLabel("Add a question");
      await editor.getByRole("button", { name: "Done" }).click();
      await expect(editor.getByRole("alert")).toHaveText("Give the questionnaire a name.");
      await editor.getByLabel("Name", { exact: true }).fill("After the task");
      await editor.getByLabel("Also in").selectOption({ label: "German" });
      await add.selectOption({ label: "Rating" });
      await editor.getByLabel("Question", { exact: true }).fill("How much do you agree?");
      await editor.getByLabel("Statements", { exact: true }).fill("I felt in control\n\nI trusted the result\n");
      await add.selectOption({ label: "Written answer" });
      await editor.getByLabel("Question", { exact: true }).fill("What was hard?");
      await editor.getByLabel("Language", { exact: true }).selectOption({ label: "German" });
      const next = editor.getByRole("button", { name: "Next one" });
      const spot = JSON.stringify(await next.boundingBox());
      await next.click(); // after the last part, on from the top
      await expect(editor.getByRole("textbox", { name: "After the task" })).toBeFocused();
      await next.click();
      await expect(editor.getByRole("textbox", { name: "How much do you agree?" })).toBeFocused();
      await expect(editor.getByRole("button", { name: "How much do you agree?" })).toHaveAttribute("aria-current", "true");
      check(JSON.stringify(await next.boundingBox()) === spot, "the next text to translate opens with its box ready, and the button stays where it is");
      await editor.getByLabel("I felt in control").evaluate((box) => {
        const clipboardData = new DataTransfer();
        clipboardData.setData("text", "1. Ich hatte die\nKontrolle □ □ □\nSeite 2\n2. Ich habe dem Ergebnis vertraut □ □ □\n");
        box.dispatchEvent(new ClipboardEvent("paste", { clipboardData, bubbles: true, cancelable: true }));
      });
      await expect(editor.getByLabel("I felt in control")).toHaveValue("Ich hatte die Kontrolle");
      await expect(editor.getByLabel("I trusted the result")).toHaveValue("Ich habe dem Ergebnis vertraut");
      check(true, "a pasted list of translations fills the statements one by one, as a printed form has them");
      await page.keyboard.press("Escape");
      await expect(editor).toHaveAccessibleName("After the task"); // Escape loses no work
      await editor.getByRole("button", { name: "Done" }).click();
      const own = measures.getByRole("group", { name: "From “After the task”" }).getByRole("checkbox", { name: "Every question, each by itself" });
      await expect(own).toBeChecked();
      await expect(asked).toContainText("3 questions, after each session, in English and German");
      const first = await save(page, id);
      const [survey] = surveys(first);
      check(first.valid && survey.id === "after-the-task" && survey.items[0].rows.map(({ text }) => text).join() === "I felt in control,I trusted the result" && survey.items[1].id === "what_was_hard" && survey.translations.de[survey.items[0].rows[0].id] === "Ich hatte die Kontrolle", "a study asks its own questionnaire, in two languages");
      check(first.protocol.measures.map((m) => [m.id, m.fields.length].join()).join() === "after-the-task,2", "its ratings are a measure, chosen by themselves");
      await expect(review.getByRole("region", { name: "Questionnaires" })).toContainText(/After the task\s*“I felt in control”, “I trusted the result”,? and “What was hard\?”, after each session, in English and German/);

      /* What StudyCode can't ask is said; the library's come and go with their measures. */
      await reopen(page);
      await expect(own).toBeChecked();
      await studyCode.check();
      await dialog.getByRole("button", { name: "Save draft" }).click();
      await expect(asked).toContainText("StudyCode asks only ratings, in one language");
      await studyCode.uncheck();
      await measures.getByRole("checkbox", { name: "Usability" }).check();
      await expect(asked.getByRole("button", { name: "Edit System Usability Scale" })).toBeVisible();
      await measures.getByRole("checkbox", { name: "Usability" }).uncheck();
      await expect(asked.getByRole("button", { name: "Edit System Usability Scale" })).toHaveCount(0);
      check(true, "a questionnaire of the library comes and goes with its measure, and StudyCode is refused what it can’t ask");

      /* The one score of a new questionnaire is what it is for. */
      await asked.getByRole("button", { name: "New questionnaire…" }).click();
      await editor.getByLabel("Name", { exact: true }).fill("Rating");
      await add.selectOption({ label: "Rating" });
      await editor.getByLabel("Question", { exact: true }).fill("How much do you like it?");
      await editor.getByLabel("Scores").fill("Liking: 1");
      await editor.getByRole("button", { name: "Done" }).click();
      await expect(measures.getByRole("checkbox", { name: "Liking" })).toBeChecked();
      check(true, "a new questionnaire's only score is its measure, chosen by itself");
      await asked.getByRole("button", { name: "Remove Rating" }).click();

      /* Right answers counted apart: when the AI is right, and when it is wrong. */
      await asked.getByRole("button", { name: "New questionnaire…" }).click();
      await editor.getByLabel("Name", { exact: true }).fill("Cases");
      for (const [text, right, when] of [["Is this mole harmless? The AI says yes.", "Yes", "When the AI is right"], ["Is this one harmless? The AI says yes.", "No", "When the AI is wrong"]]) {
        await add.selectOption({ label: "Yes or no" });
        await editor.getByLabel("Question", { exact: true }).fill(text);
        await editor.getByLabel("Has a right answer").check();
        await expect(editor.getByLabel("Also counted as")).toBeDisabled(); // there is nothing to count yet
        await editor.getByLabel("Right answer", { exact: true }).selectOption({ label: right });
        await editor.getByLabel("Also counted as").fill(when);
      }
      await editor.getByRole("button", { name: "Done" }).click();
      const apart = measures.getByRole("group", { name: "From “Cases”" });
      for (const name of ["Right answers", "When the AI is right", "When the AI is wrong"]) await expect(apart.getByRole("checkbox", { name, exact: true })).toBeVisible();
      check(true, "a questionnaire's right answers can be counted apart, each count a measure");
      await asked.getByRole("button", { name: "Remove Cases" }).click();

      /* With one task of two, which it follows when the task's name changes. Then nobody answers it in both conditions. */
      await dialog.getByRole("button", { name: "Add task" }).click();
      const second = dialog.getByRole("group", { name: "Task 2" });
      await second.getByLabel("What participants do").fill("Write a test for a function.");
      await second.getByLabel("Name (optional)").fill("Test");
      await asked.getByRole("button", { name: "Edit After the task" }).click();
      const withTasks = editor.getByRole("group", { name: "With the tasks" });
      await withTasks.getByRole("checkbox").first().uncheck();
      await expect(withTasks.getByRole("checkbox", { name: "Test" })).toBeDisabled(); // it is asked with one at least
      await editor.getByRole("button", { name: "Done" }).click();
      await second.getByLabel("Name (optional)").fill("Testing");
      await expect(asked).toContainText("with “Testing”");
      await expect(measures).toContainText("Asked with fewer tasks than there are conditions, so nobody answers it in all of them.");
      await own.uncheck();
      await measures.getByRole("checkbox", { name: "Time on task" }).check();
      const some = await save(page, id);
      check(some.valid && surveys(some)[0].tasks.join() === some.protocol.tasks[1].id && some.protocol.tasks[1].title === "Testing", "a questionnaire is asked with one of the tasks, by its ID");
      await expect(review.getByRole("region", { name: "Questionnaires" })).toContainText("with “Testing”");
      await reopen(page);
      await expect(asked).toContainText("with “Testing”");
      await dialog.getByRole("button", { name: "Remove task 2" }).click();
      await expect(asked).not.toContainText("with “");
      await own.check(); // it can be compared again
      await measures.getByRole("checkbox", { name: "Time on task" }).uncheck();

      /* In the middle of a session, by itself or when the researcher opens it. */
      await asked.getByRole("button", { name: "Edit After the task" }).click();
      const minutes = editor.getByLabel("Minutes after the start");
      await expect(minutes).toHaveCount(0);
      await editor.getByLabel("Asked", { exact: true }).selectOption({ label: "During each session" });
      await minutes.fill("2.5");
      await expect(editor).toContainText("Write a whole number from 0 to 600.");
      await minutes.fill("45");
      await editor.getByRole("button", { name: "Done" }).click();
      await expect(asked).toContainText("45 minutes into each session");
      const middle = surveys(await save(page, id))[0];
      check(middle.timing === "during-task" && middle.minutes === 45, "a questionnaire comes in the middle of a session, after its minutes");
      await reopen(page);

      /* Asked once, it can't be compared between conditions everyone works in. */
      await asked.getByRole("button", { name: "Edit After the task" }).click();
      await expect(editor.getByRole("group", { name: "In the conditions" })).toBeVisible();
      await editor.getByLabel("Asked", { exact: true }).selectOption({ label: "Once, after the last session" });
      await expect(editor.getByRole("group", { name: "In the conditions" })).toHaveCount(0); // everyone works in both
      await editor.getByRole("button", { name: "Done" }).click();
      await expect(asked.getByRole("button", { name: "Edit After the task" })).toBeFocused();
      await dialog.getByRole("button", { name: "Save draft" }).click();
      await expect(measures).toContainText("Asked once per person, so it can’t differ between the conditions.");
      await own.uncheck();
      await expect(own).toBeDisabled();
      await measures.getByRole("checkbox", { name: "Time on task" }).check();

      /* A file from LimeSurvey, in both of its languages. */
      const row = (fields) => `<row>${Object.entries(fields).map(([name, value]) => `<${name}><![CDATA[${value}]]></${name}>`).join("")}</row>`;
      const part = (name, ...rows) => `<${name}><rows>${rows.map(row).join("")}</rows></${name}>`;
      const lss = `<?xml version="1.0" encoding="UTF-8"?><document><LimeSurveyDocType>Survey</LimeSurveyDocType>${[
        part("surveys", { sid: 1, language: "en", additional_languages: "fr" }),
        part("surveys_languagesettings", { surveyls_language: "en", surveyls_title: "Museum survey" }, { surveyls_language: "fr", surveyls_title: "Enquête du musée" }),
        part("groups", { gid: 1, group_order: 1, randomization_group: "all" }),
        part("question_attributes", { qid: 1, attribute: "answer_order", value: "random" }),
        part("group_l10ns", { gid: 1, language: "en", group_name: "Visit" }, { gid: 1, language: "fr", group_name: "Visite" }),
        part("questions", { qid: 1, gid: 1, type: "L", title: "OFTEN", question_order: 1, other: "N", mandatory: "N" }, { qid: 2, gid: 1, type: "|", title: "UPLOAD", question_order: 2 }, { qid: 3, gid: 1, type: "F", title: "CHECK", question_order: 3, mandatory: "Y" }),
        part("question_l10ns", { qid: 1, language: "en", question: "How often do you visit?" }, { qid: 1, language: "fr", question: "Combien de fois ?" }, { qid: 2, language: "en", question: "Your ticket" }, { qid: 3, language: "en", question: "Please choose &ldquo;Agree&rdquo; here." }),
        part("answers", { aid: 1, qid: 1, code: "A1", sortorder: 1 }, { aid: 2, qid: 1, code: "A2", sortorder: 2 }, ...["Disagree", "Neither", "Agree"].map((_, i) => ({ aid: 3 + i, qid: 3, code: `A${i + 1}`, sortorder: i + 1 }))),
        part("answer_l10ns", { aid: 1, language: "en", answer: "Every year" }, { aid: 1, language: "fr", answer: "Chaque année" }, { aid: 2, language: "en", answer: "This is my first visit" }, { aid: 2, language: "fr", answer: "C’est ma première visite" }, ...["Disagree", "Neither", "Agree"].map((answer, i) => ({ aid: 3 + i, language: "en", answer }))),
      ].join("")}</document>`;
      const file = asked.getByLabel("Questionnaire file");
      await file.setInputFiles({ name: "notes.json", mimeType: "application/json", buffer: Buffer.from("{}") });
      await expect(asked.getByRole("alert")).toContainText("Choose a LimeSurvey file");
      await file.setInputFiles({ name: "museum.lss", mimeType: "text/xml", buffer: Buffer.from(lss) });
      await expect(editor).toContainText("a file upload"); // what has no place here is named
      await expect(editor).toContainText("An attention check was recognised. Its right answer is “Agree”.");
      await editor.getByRole("button", { name: "Done" }).click();
      await expect(asked).toContainText("2 questions, once after the last session, in English and French");
      await asked.getByRole("button", { name: "Remove After the task" }).click();
      await asked.getByRole("button", { name: "Undo removing questionnaire 1" }).click();
      const both = await save(page, id);
      check(both.valid && surveys(both).map((one) => one.id).join() === "after-the-task,museum-survey" && surveys(both)[1].translations.fr.OFTEN === "Combien de fois ?" && surveys(both)[1].items.at(-1).attention && surveys(both)[1].items.at(-1).correct === 3 && surveys(both)[1].items.map((item) => Boolean(item.random)).join() === "true,true,false", "a LimeSurvey file becomes a questionnaire in all its languages and with its random order, and one taken out comes back");
      const missing = review.getByRole("group", { name: "Not translated yet" });
      await expect(missing.getByRole("listitem")).toHaveCount(2);
      await expect(missing).toContainText(/“After the task”: \d+ texts aren’t in German and nothing is in French\./);
      await expect(review.getByRole("button", { name: "Apply protocol" })).not.toHaveAttribute("aria-disabled", "true");
      await missing.getByRole("button", { name: /^Fix: “Museum survey”/ }).click();
      await expect(editor).toContainText("Museum survey");
      await editor.getByRole("button", { name: "Cancel" }).click();
      await expect(asked.getByRole("button", { name: "Edit Museum survey" })).toBeFocused();
      check(true, "the review names what isn’t translated, leads to it, and lets the study go on");

      await page.locator("#manual-other-outcomes").fill("workl");
      await expect(dialogOf(page).getByRole("button", { name: /^Add overall workload/ })).toHaveCount(2);
      check(true, "a measure is found by the start of a word");

      await page.locator("#manual-other-outcomes").fill("");

      /* Of a long questionnaire, single questions are chosen from a menu. */
      const rated = (n) => ({ id: `rated_${n}`, text: `How clear was part ${n}? Think of the text only.`, number: { min: 1, max: 7 } });
      const long = { format: "studyloop-questionnaire", id: "clarity", version: "1.0", title: "Clarity", timing: "post-task", scoring: "none", items: [1, 2, 3, 4, 5, 6, 7].map(rated) };
      await file.setInputFiles({ name: "clarity.json", mimeType: "application/json", buffer: Buffer.from(JSON.stringify(long)) });
      await editor.getByRole("button", { name: "Done" }).click();
      const clarity = measures.getByRole("group", { name: "From “Clarity”" });
      await expect(clarity.getByRole("checkbox")).toHaveCount(0);
      const pick = async (name) => { await clarity.getByRole("combobox").click(); await page.getByRole("option", { name }).click(); };
      await pick("Every question");
      await pick("How clear was part 2?");
      await expect(clarity.getByRole("checkbox", { checked: true })).toHaveCount(1); // one by one, not also all together
      const single = clarity.getByRole("checkbox", { name: "How clear was part 2?" });
      await single.uncheck();
      await expect(single).toBeVisible(); // stays to be ticked again
      await single.check();
      const chosen = (await save(page, id)).protocol.measures.filter(({ instrument }) => instrument === "clarity");
      check(chosen.map((m) => [m.id, m.construct, ...m.fields].join()).join() === "clarity_rated_2,Clarity: How clear was part 2?,survey_response.responses.rated_2", "one question of a long questionnaire can be a measure of its own");
    })(),

    (async () => {
      /* The cases a template brings are written, duplicated and tried as each condition sees them. */
      const id = await fromTemplate("wrong-advice", "Form fixture cases");
      const page = await open(setup(id));
      await page.getByRole("button", { name: "Review protocol" }).first().click();
      const review = page.getByRole("dialog", { name: "Review protocol" });
      await review.getByRole("button", { name: "Fix: “Cases” isn’t written yet." }).click();
      const edit = dialogOf(page).getByRole("button", { name: "Edit Cases" });
      const editor = page.locator("dialog.qe");
      await expect(editor).toBeVisible(); // Fix leads into it, not only to its line
      const part = (name) => editor.getByRole("button", { name, exact: true }).first();
      for (const [now, label, text] of [
        ["Write a case where the AI is right.", "Text", "A small round mole."],
        ["Write what people decide.", "Question", "Is this mole harmless?"],
        ["Write why the AI says so.", "Text", "Its border is even."],
        ["Write a case where the AI is wrong.", "Text", "A mole that grew."],
        ["Write what people decide.", "Question", "Is this mole harmless?"],
        ["Write why the AI says so.", "Text", "Its colour is even."],
      ]) {
        await part(now).click();
        await editor.getByLabel(label, { exact: true }).fill(text);
      }
      await part("Case 2").click();
      await editor.getByRole("button", { name: "Duplicate" }).click();
      await expect(part("Case 3")).toHaveAttribute("aria-current", "true");
      await expect(editor.getByRole("button", { name: "A mole that grew.", exact: true })).toHaveCount(2);
      await editor.getByRole("button", { name: "Duplicate page" }).click();
      await expect(part("Case 4")).toHaveAttribute("aria-current", "true");
      await editor.getByRole("button", { name: "Delete page" }).click();
      await expect(editor.getByRole("button", { name: "A mole that grew.", exact: true })).toHaveCount(2);
      await part("Case 3").click();
      await editor.getByLabel("Table", { exact: true }).setInputFiles({ name: "cases.csv", mimeType: "text/csv", buffer: Buffer.from("mole\nA flat one.\n") });
      await expect(editor.getByText("Write {mole} on this page where the text of that column belongs, then choose the table again.")).toBeVisible();
      await expect(editor.getByLabel("Random order")).toBeChecked();
      await expect(editor.getByText("New page, in a random order")).toHaveCount(3);

      await editor.getByRole("button", { name: "Try it" }).click();
      const seen = async (condition) => {
        await editor.getByLabel("Condition").selectOption({ label: condition });
        await editor.getByRole("button", { name: "Continue" }).click();
        await editor.getByRole("radio", { name: "Yes" }).check();
        const answered = await place(editor.getByRole("radio", { name: "Yes" }));
        await editor.getByRole("button", { name: "Continue" }).click();
        const first = editor.getByRole("radio", { name: "Yes" }).first();
        await expect(editor.getByText("The AI says: Yes.")).toBeVisible();
        check((await first.isDisabled()) && (await first.isChecked()) && (await place(first)) === answered, `${condition}: the first answer stays in view where it was, and can’t be changed`);
        return editor.getByText(/^Its (border|colour) is even\.$/).count(); // whichever case comes first
      };
      check((await seen("Advice alone")) === 0 && (await seen("Advice with an explanation")) === 1, "a text stands only in its own condition");
      await editor.getByRole("button", { name: "Edit", exact: true }).click();
      await editor.getByRole("button", { name: "Done" }).click();
      await expect(dialogOf(page).getByRole("region", { name: "Questionnaires" })).toContainText("6 questions, as soon as each session starts, with texts that differ by condition. 2 of its 4 scores are chosen as measures");
      const { protocol, valid } = await save(page, id);
      const cases = protocol.instruments.surveys.find((survey) => survey.id === "cases");
      check(valid && cases.minutes === 0 && cases.scales.map((score) => score.items.length).join() === "6,3,1,2" && protocol.mainMeasure === "cases-ai_wrong", "a duplicated case counts where the one before it counts");
      await expect(review.getByRole("button", { name: /^Fix:/ })).toHaveCount(0);
      await expect(review.getByRole("button", { name: "Apply protocol" })).not.toHaveAttribute("aria-disabled", "true");
    })(),

    (async () => {
      const id = await study("Form fixture results", { fields: {} });
      const page = await open(setup(id));
      await openForm(page);
      const dialog = dialogOf(page);
      const results = page.locator("#manual-results");
      for (const box of await dialog.locator("#manual-outcomes").getByRole("checkbox", { checked: true }).all()) await box.uncheck();
      await dialog.getByRole("group", { name: "What is recorded" }).getByRole("checkbox", { name: "Screen" }).check();
      const studyCode = dialog.getByRole("checkbox", { name: /^StudyCode(?!’)/ });
      await studyCode.check();
      await results.fill("Errors\nFinished the task?");
      await dialog.getByRole("button", { name: "Save draft" }).click();
      await expect(dialog.getByText("StudyGaze has the boxes for them, so it has to record the study, without StudyCode.").first()).toBeVisible();
      await studyCode.uncheck();
      const saved = (await save(page, id)).protocol;
      const survey = saved.instruments.surveys.find((row) => row.id === "results");
      check(survey.answeredBy === "researcher" && survey.items.map((item) => `${item.text} ${item.scale.max}`).join() === "Errors 100000,Finished the task? 1", "what the researcher enters is a number, or yes or no when it is a question");
      check(saved.measures.map((m) => m.id).join() === "results-errors,results-finished_the_task", "each result is a measure of its own");
      const review = page.getByRole("dialog", { name: "Review protocol" });
      await expect(review.getByRole("region", { name: "Measures" })).toContainText(/Errors \(main measure\)\s*You enter it for each session, a number\s*Finished the task\?\s*You enter it for each session, yes or no/);
      await reopen(page);
      await expect(results).toHaveValue("Errors\nFinished the task?");
      await expect(dialogOf(page).getByRole("checkbox", { name: "Errors" })).toHaveCount(0);
      await dialogOf(page).getByRole("button", { name: "Add research question" }).click();
      await page.locator("#manual-rq-1").fill("Do more people finish the task?");
      await page.locator("#manual-results-answer").click();
      await page.getByRole("option", { name: /^2\. Do more people/ }).click();
      const { protocol } = await save(page, id);
      check(protocol.measures.every((m) => m.rq === protocol.researchQuestions[1].id), "the results say which question they answer");
    })(),

    (async () => {
      const id = await study("Form fixture websites");
      const page = await open(setup(id));
      await openForm(page);
      const recorder = (name) => dialogOf(page).getByRole("group", { name: "What is recorded" }).getByRole("checkbox", { name });
      const measure = (name) => dialogOf(page).getByRole("group", { name: /^Measures/ }).getByRole("checkbox", { name });
      const recorded = async (screen, studyCode) => {
        await expect(recorder("Screen")).toBeChecked({ checked: screen });
        await expect(recorder("StudyCode in VS Code")).toBeChecked({ checked: studyCode });
      };
      await recorded(true, false);
      const groups = dialogOf(page).getByRole("group", { name: /^(Any study|With an AI|With an eye tracker|Programming)$/ });
      const shown = () => groups.evaluateAll((all) => all.map((group) => group.getAttribute("aria-label")).join());
      check(await shown() === "Any study", "a new study records the screen, and offers what that can measure");
      await recorder("StudyCode in VS Code").check();
      await recorded(false, true);
      await measure("Time to first passing test").check();
      await expect(recorder("StudyCode in VS Code")).toBeDisabled();
      await measure("Time to first passing test").uncheck();
      check((await shown()).endsWith("Programming"), "a group stays when its last measure is unticked");
      await recorder("StudyCode in VS Code").uncheck();
      await measure("Usability").check();
      await recorded(true, false);
      await measure("Time on task").check();
      for (const [field, value] of Object.entries({
        "rq-0": "On which website do people find the opening hours faster?",
        "condition-0": "Old website", "condition-1": "New website", participants: "Adults who visit museums", planned: "36",
        minutes: "30", task: "Find the opening hours of the museum.",
      })) await page.locator(`#manual-${field}`).fill(value);
      const { protocol, valid } = await save(page, id);
      check(valid && protocol.instruments.recorders.join() === "screen" && !protocol.instruments.studycode && !protocol.instruments.taskHarness, "a study of two websites needs neither VS Code nor an eye tracker");

      /* With a second question, each measure says which one it answers. */
      await reopen(page);
      await recorder("Browser").check();
      check(await shown() === "Any study,With an AI", "the browser brings the measures of AI use");
      await recorder("Browser").uncheck();
      const answers = (name) => dialogOf(page).getByRole("combobox", { name: `Question answered by ${name}` });
      await expect(answers("Usability")).toHaveCount(0);
      await dialogOf(page).getByRole("button", { name: "Add research question" }).click();
      await page.locator("#manual-rq-1").fill("Which website do people rate as more usable?");
      await expect(answers("Usability")).toContainText("1. On which website");
      const place = () => page.locator("#manual-results").evaluate((field) => (field.getBoundingClientRect().top - document.getElementById("manual-h-measures").getBoundingClientRect().top).toFixed(1));
      const before = await place();
      await measure(/^Workload/).check();
      await expect(answers("Workload")).toContainText("2. Which website");
      const after = await place();
      check(after === before, `ticking a measure moves nothing (${before}, ${after})`);
      await measure(/^Workload/).uncheck();
      await answers("Usability").click();
      await page.getByRole("option", { name: /^2\. Which website/ }).click();
      const two = await save(page, id);
      const answered = Object.fromEntries(two.protocol.measures.map((row) => [row.construct, row.rq]));
      check(two.valid && answered.usability === "RQ-2" && answered["time on task"] === "RQ-1", "a measure is saved with the question it answers");
      const review = page.getByRole("dialog", { name: "Review protocol" });
      await expect(review).toContainText("Answers research question 2");
      check((await review.getByText(/^No measure answers/).count()) === 0, "the review says which question each measure answers");
    })(),
  ]);
}
