/* Protocol: the conversation, the plan and similar studies beside it, Compare methods,
 * and the states around them (no assistant, applied, interrupted). */
const change = (moveId, proposal = "People: 24 in total", extra = {}) => ({ moveId, kind: "set-plan", target: "plan", proposal, status: "accepted", grounding: [], ...extra });
const MAP = new URL("../../../protocol/examples/evidence-workflow-demo.json", import.meta.url).pathname;
const ask = (text) => ({ turnId: `r-${text.length}`, role: "researcher", text, moves: [], recommendations: [] });
const reply = (turnId, text, moves = [], extra = {}) => ({ turnId, role: "platform", text, moves, questions: [], recommendations: [], source: "llm", ...extra });
const event = (name, data) => `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`;
const done = (turnId, text, extra = {}) => event("done", { researcherTurnId: `r-${turnId}`, ...reply(turnId, text), ...extra });

/** Serve a fixed conversation; count what is undone; optionally answer messages. */
async function mockChat(page, id, turns, { available = true, stream } = {}) {
  const decisions = [];
  await page.route(`**/studies/${id}/conversation`, (route) =>
    route.request().resourceType() === "document" ? route.continue() : route.fulfill({ json: { turns, assistantAvailable: available } }));
  await page.route(`**/studies/${id}/conversation/moves/*/decision`, (route) => {
    const moveId = decodeURIComponent(route.request().url().split("/moves/")[1].split("/")[0]);
    decisions.push({ moveId, ...route.request().postDataJSON() });
    return route.fulfill({ json: { moveId, status: route.request().postDataJSON().status } });
  });
  if (stream) await page.route(`**/studies/${id}/conversation/turns/stream`, (route) =>
    route.fulfill({ status: 200, headers: { "content-type": "text/event-stream" }, body: stream(route.request().postDataJSON()) }));
  return decisions;
}

export default async function chat({ base, open, place, post, study, fromTemplate, check, expect, shot }) {
  /** Save the protocol form's fields over a study's draft. */
  const save = (id, title, fields = {}) =>
    post(`/studies/${id}/quick-protocol`, {
      title,
      researchQuestions: ["Does access to an AI assistant change debugging time?"],
      design: "within-subjects",
      conditions: ["Without AI", "With Copilot"],
      participantDescription: "Early-career Python developers",
      plannedParticipants: 20,
      taskDescription: "Fix a seeded bug in a synthetic Python repository.",
      sessionMinutes: 60,
      measures: ["Time to first passing test"],
      measureIds: ["E1"],
      typedMeasures: true,
      counterbalanced: true,
      ...fields,
    });
  const review = (page) => page.getByRole("dialog", { name: "Review protocol" });
  const openReview = async (page, id) => {
    await page.goto(`${base}/studies/${id}?tab=protocol`);
    await page.locator("button:visible", { hasText: "Review protocol" }).first().click();
    await expect(review(page).getByRole("heading", { name: "Tasks" })).toBeVisible();
  };
  const [blank, applied, changed, papers, follow, cut, shortStudy, noModel] = await Promise.all([
    study("Chat fixture, empty"),
    study("Chat fixture, applied", { apply: true }),
    study("Chat fixture, undo"),
    study("Chat fixture, similar studies"),
    study("Chat fixture, answers"),
    study("Chat fixture, interrupted"),
    study("Chat fixture, short window"),
    study("Chat fixture, no assistant"),
  ]);
  const planned = [ask("Plan a debugging study."), reply("p1", "Everyone does **both**:\n\n- One bug with Copilot\n- One without", [change("m1")])];
  const beside = (page) => page.getByRole("complementary", { name: "Beside the chat" });

  await Promise.all([
    (async () => {
      const page = await open();
      const decisions = await mockChat(page, changed, planned);
      await page.goto(`${base}/studies/${changed}?tab=protocol`);
      const thread = page.getByRole("region", { name: "Conversation" });
      const undo = thread.getByRole("button", { name: "Undo", exact: true });
      await expect(undo).toBeVisible();
      await shot(page, "open-draft");
      const places = () => Promise.all([thread.getByText("One without"), page.getByRole("textbox", { name: "Message the design assistant" }), beside(page).getByText("Participants")]
        .map(async (part) => (await part.boundingBox()).y));
      const before = await places();
      await undo.click();
      const redo = thread.getByRole("button", { name: "Redo", exact: true });
      await expect(redo).toBeFocused();
      await expect(thread.getByText("Change undone.")).toBeVisible();
      await redo.click();
      await expect(undo).toBeFocused();
      await expect.poll(() => decisions.map((d) => `${d.moveId}:${d.status}`).join()).toBe("m1:rejected,m1:accepted");
      check(true, "a change to the plan can be undone and made again, by the same button");
      check((await places()).join() === before.join(), "undoing a change moves nothing on the page");
      await page.route(`**/studies/${changed}/conversation/moves/*/decision`, (route) => route.fulfill({ status: 503, json: { detail: "Try again in a moment." } }));
      await undo.click();
      await expect(page.getByRole("alert")).toContainText("Try again in a moment.");
      await expect(undo).toBeVisible();
      check(true, "a change that can't be undone says so and stays as it is");
    })(),

    (async () => {
      const page = await open();
      const study = (n, extra = {}) => ({ ref: `doi:10.1234/s${n}`, identifier: `doi:10.1234/s${n}`, title: `Study ${n} of debugging with assistants`, authors: ["Shraddha Barke", "Ann Other"], year: 2023, venue: "OOPSLA", abstract: "Twenty people took part.", inStudy: false, ...extra });
      await mockChat(page, papers, [ask("Plan it."), reply("p1", "Most such studies let the same people do both (Barke et al. 2023).", [change("m1")], {
        recommendations: [study(1, { cited: "Barke et al. 2023", people: "20 participants", design: "within" }), study(2, { inStudy: true })],
      })]);
      const added = [];
      await page.route(`**/studies/${papers}/papers/from-graph`, (route) => {
        added.push(route.request().postDataJSON().ref);
        return added.length === 1 ? route.fulfill({ status: 502, json: { detail: "Semantic Scholar didn't answer." } }) : route.fulfill({ json: { studyId: papers, paperRef: added[0], title: "Study 1", edgesPending: false } });
      });
      await page.goto(`${base}/studies/${papers}?tab=protocol`);
      await expect(page.getByRole("region", { name: "Conversation" }).getByRole("link", { name: "Barke et al. 2023" })).toHaveAttribute("href", "https://doi.org/10.1234/s1");
      check(true, "a study named in a reply links to its paper");
      await beside(page).getByRole("radio", { name: "Similar studies" }).click();
      const list = beside(page).getByRole("region", { name: "Similar studies" });
      await expect(list.getByText("20 participants, within-subjects")).toBeVisible();
      await expect(list.getByRole("button", { name: "In this study" })).toHaveCount(1);
      const add = list.getByRole("article", { name: /^Study 1/ }).getByRole("button");
      await add.click();
      await expect(page.getByText("The paper wasn’t added. Check the connection and try again.").first()).toBeVisible();
      await expect(add).toHaveAccessibleName("Add to study");
      await add.click();
      await expect(add).toHaveAccessibleName("In this study");
      await expect(add).toBeFocused();
      check(added.length === 2, "a similar study can be added to the study's papers, and one that wasn't says so");
      const compare = beside(page).getByRole("button", { name: "Compare methods…" });
      await compare.click();
      await expect(page.getByRole("heading", { name: "Compare methods" })).toBeFocused();
      await page.keyboard.press("Escape");
      await expect(compare).toBeFocused();
      check(true, "Compare methods opens with focus on its title and returns focus to its button");
      await page.reload();
      await expect(beside(page).getByRole("radio", { name: "Similar studies" })).toBeChecked();
      check(true, "what stands beside the chat is remembered for the study");
    })(),

    (async () => {
      const page = await open();
      await mockChat(page, follow, [ask("Plan it."), reply("p1", "Two things first.", [], { questions: [{ ask: "Who takes part?", options: ["Students", "Developers"] }] })], {
        stream: () => event("stage", { text: "reading" }) + done("p2", "## Next\nThanks. **Noted**.", { questions: [{ ask: "Which design fits the study?", options: ["Within", "Between"] }], moves: [change("n1")] }),
      });
      await page.goto(`${base}/studies/${follow}?tab=protocol`);
      await page.getByRole("group", { name: "Answers to: Who takes part?" }).getByRole("button", { name: "Students" }).press("Enter");
      await expect(page.getByText("Which design fits the study?", { exact: true })).toBeVisible();
      await expect(page.getByRole("group", { name: "Answers to: Who takes part?" })).toHaveCount(0);
      check(true, "only the latest question offers its answers");
      /* Focus returns one frame after the reply is drawn. */
      await expect.poll(() => page.evaluate(() => document.activeElement?.tagName)).not.toBe("BODY");
      check(true, "when a reply arrives, focus stays in the conversation, never on the page");
      const said = page.getByTestId("announcer");
      await expect(said).toContainText("Question: Which design fits the study? 2 answers to choose from. The protocol changed.");
      check(!/[*#`]/.test(await said.innerText()), "a reply is announced in plain words with its question and what it changed");
      check(await page.locator("ol[aria-label=Messages] .sr-only", { hasText: "You:" }).count() >= 1, "the researcher's messages are named for screen readers");
    })(),

    (async () => {
      const page = await open();
      await mockChat(page, cut, planned, { stream: () => event("token", { text: "Partial" }) });
      await page.goto(`${base}/studies/${cut}?tab=protocol`);
      const composer = page.getByRole("textbox", { name: "Message the design assistant" });
      await composer.fill("A message that will be cut off");
      await composer.press("Enter");
      await expect(page.getByRole("region", { name: "Study design chat" }).getByText("The reply was interrupted. Your message is back in the box.")).toBeVisible();
      await expect(page.getByRole("button", { name: "Try again" })).toBeVisible();
      check(await page.getByRole("button", { name: "Undo", exact: true }).count() === 1 && await page.getByRole("button", { name: "Edit details" }).count() === 1,
        "an interrupted reply keeps Undo and the tools, and offers Try again");
      await expect(composer).toHaveValue("A message that will be cut off");
      await page.reload();
      await expect(page.getByRole("textbox", { name: "Message the design assistant" })).toHaveValue("A message that will be cut off");
      check(true, "the message being written survives a reload");
    })(),

    (async () => {
      const page = await open();
      const why = "The account at the language model’s provider has used up its budget.";
      await mockChat(page, blank, [], { stream: () => event("error", { detail: why, status: 503 }) });
      await page.goto(`${base}/studies/${blank}?tab=protocol`);
      const composer = page.getByRole("textbox", { name: "Message the design assistant" });
      await composer.fill("Is dark mode harder to read?");
      const place = () => composer.boundingBox();
      const before = await place();
      await composer.press("Enter");
      const alert = page.getByRole("alert").filter({ hasText: why });
      await expect(alert).toBeVisible();
      await expect(composer).toHaveValue("Is dark mode harder to read?");
      const [box, notice] = [await place(), await alert.boundingBox()];
      check(box.y === before.y && box.height === before.height && notice.y > box.y + box.height && notice.y < box.y + box.height + 120,
        "a message the model didn't answer is back in its box, with the reason just below, and nothing has moved");
      await alert.getByRole("link", { name: "Settings" }).click();
      await expect(page).toHaveURL(/\/settings$/);
      check(true, "the reason leads to Settings, where another model can be connected");
    })(),

    (async () => {
      const page = await open();
      /* The server never sees this message, so the study's state after it is mocked too. */
      let sent = 0;
      await mockChat(page, applied, [ask("Is it ready?"), reply("p1", "Yes.")], {
        stream: () => { sent++; return done("p2", "Now 30 people.", { moves: [change("a1", "People: 30 in total")] }); },
      });
      await page.route(`**/studies/${applied}/summary`, async (route) => {
        const response = await route.fetch();
        const json = await response.json();
        await route.fulfill({ response, json: sent ? { ...json, draftState: "changed" } : json });
      });
      await page.goto(`${base}/studies/${applied}?tab=protocol`);
      await expect(page.getByText("Applied", { exact: true }).filter({ visible: true })).toBeVisible();
      await expect(page.getByRole("link", { name: "Plan recruitment" })).toHaveClass(/control-primary/);
      await expect(page.getByRole("button", { name: "Review protocol" })).toHaveCount(0);
      await page.getByRole("textbox", { name: "Message the design assistant" }).fill("Make it 30 people");
      await page.keyboard.press("Enter");
      await expect(page.getByText("Changes not applied", { exact: true }).filter({ visible: true })).toBeVisible();
      check(await page.getByText("Applied", { exact: true }).count() === 0, "after a change the page never says the protocol is applied");
      await expect(page.getByRole("button", { name: "Review protocol" })).toHaveClass(/control-primary/);
      check(await page.getByRole("link", { name: "Plan recruitment" }).count() === 0, "the one filled button is the next step: recruiting for an applied protocol, reviewing a changed one");
      const page2 = await open();
      await mockChat(page2, applied, []);
      await page2.goto(`${base}/studies/${applied}?tab=protocol`);
      await expect(page2.getByRole("heading", { name: "Protocol", exact: true })).toBeVisible();
      await expect(page2.getByText("Applied", { exact: true }).filter({ visible: true })).toBeVisible();
      await expect(page2.getByRole("link", { name: "Plan recruitment" })).toHaveAttribute("href", /tab=plan/);
      check(true, "an applied study opens on its protocol, with Plan recruitment as the next step");
      await expect(beside(page2)).toHaveCount(0);
      check(true, "an applied study without messages shows its protocol once, not again beside it");
      await expect(beside(page).getByRole("button", { name: "Review protocol" })).toBeVisible();
      await page.setViewportSize({ width: 800, height: 800 });
      await expect(beside(page)).toBeHidden();
      const show = page.getByRole("radiogroup", { name: "Show", exact: true });
      const top = async () => (await show.boundingBox()).y;
      const before = await top();
      await show.getByRole("radio", { name: "Protocol" }).click();
      await expect(beside(page).getByRole("button", { name: "Review protocol" })).toBeVisible();
      await expect(page.getByRole("region", { name: "Conversation" })).toBeHidden();
      check(await top() === before, "without room for both, one switch goes between the chat and its protocol, and stays where it is");
      await show.getByRole("radio", { name: "Chat" }).click();
      await expect(page.getByText("Now 30 people.", { exact: true })).toBeVisible();
    })(),

    (async () => {
      const id = await study("Chat fixture, methods", { fields: { design: "within-subjects" } });
      const page = await open();
      await mockChat(page, id, [ask("Which design fits?"), reply("m1", "Compare the published ones.")]);
      await page.goto(`${base}/studies/${id}?tab=protocol`);
      await beside(page).getByRole("radio", { name: "Similar studies" }).click();
      await page.getByRole("button", { name: "Compare methods…" }).click();
      const dialog = page.getByRole("dialog", { name: "Compare methods" });
      await expect(dialog.getByRole("heading", { name: "No evidence map yet" })).toBeVisible();
      const size = await place(dialog);
      await dialog.locator("input[type=file]").setInputFiles({ name: "notes.json", mimeType: "application/json", buffer: Buffer.from("not a map") });
      await expect(dialog.getByRole("alert")).toContainText("isn’t an evidence map");
      await dialog.locator("input[type=file]").setInputFiles(MAP);
      const method = (name) => dialog.getByRole("navigation", { name: "Methods" }).getByRole("button", { name });
      await expect(method("Between-subjects")).toContainText("Not checked yet");
      await expect(dialog.getByRole("alert")).toHaveCount(0);
      const use = dialog.getByRole("button", { name: "Use this design" });
      await expect(use).toBeDisabled();
      const source = dialog.getByRole("checkbox", { name: "This fits my study" });
      const stood = await place(source);
      for (const [label, choice] of [["Participants", "Novice Python developers"], ["Task", "Fix a Python bug"], ["Measure", "Completion time"]]) {
        await dialog.getByRole("combobox", { name: label }).click();
        await page.getByRole("option", { name: choice }).click();
        await expect(dialog.getByRole("combobox", { name: label })).toHaveText(choice);
      }
      await source.check();
      await expect(method("Between-subjects")).toContainText("Fits with conditions");
      check((await place(source)) === stood && (await place(dialog)) === size, "answering, confirming a source and importing a map move nothing in Compare methods");
      await method("Within-subjects").click();
      await expect(use).toBeDisabled();
      await method("Between-subjects").click();
      await use.click();
      await expect(dialog).toHaveCount(0);
      await beside(page).getByRole("radio", { name: "Protocol" }).click();
      await expect(beside(page).getByText(/^Between-subjects: each participant does one condition/)).toBeVisible();
      check(true, "a confirmed design is in the protocol at once");
    })(),

    (async () => {
      const page = await open();
      await mockChat(page, noModel, [], { available: false });
      await page.goto(`${base}/studies/${noModel}?tab=protocol`);
      await expect(page.getByRole("button", { name: "Enter protocol details" }).first()).toBeVisible();
      await expect(page.getByRole("link", { name: "Connect a model" })).toHaveAttribute("href", "/settings");
      const text = await page.getByRole("region", { name: "Conversation" }).innerText();
      check(!/LLM_|API_KEY|BASE_URL/.test(text) && await page.getByRole("textbox", { name: "Message the design assistant" }).count() === 0,
        "without an assistant, the page offers to connect a model or fill in the form, and names no server settings");
      // What the form writes into the conversation is a record: the page stays on the protocol.
      await save(noModel, "Chat fixture, no assistant");
      for (const available of [false, true]) {
        const saved = await open();
        await saved.route(`**/studies/${noModel}/conversation`, async (route) => {
          const response = await route.fetch();
          await route.fulfill({ response, json: { ...await response.json(), assistantAvailable: available } });
        });
        await saved.route(`**/studies/${noModel}/conversation/turns/stream`, (route) =>
          route.fulfill({ status: 200, headers: { "content-type": "text/event-stream" }, body: done("p9", "Twenty is enough.") }));
        await saved.goto(`${base}/studies/${noModel}?tab=protocol`);
        await expect(saved.getByRole("heading", { name: "Protocol", exact: true })).toBeVisible();
        for (const text of ["Early-career Python developers", "Fix a seeded bug in a synthetic Python repository"])
          await expect(saved.getByText(text, { exact: true })).toBeVisible();
        await expect(saved.getByRole("list", { name: "Messages" })).toHaveCount(0);
        await expect(beside(saved)).toHaveCount(0);
        await expect(saved.getByRole("button", { name: "Review protocol" })).toHaveClass(/control-primary/);
        check(true, `a protocol from the form is the whole page ${available ? "with" : "without"} an assistant, with its tasks and who takes part`);
        if (!available) continue;
        await saved.getByRole("textbox", { name: "Message the design assistant" }).fill("Is 20 enough?");
        await saved.getByRole("button", { name: "Send", exact: true }).click();
        const messages = saved.getByRole("list", { name: "Messages" });
        await expect(messages.getByText("Twenty is enough.")).toBeVisible();
        await expect(messages.getByText(/Protocol details entered manually/)).toBeAttached();
        await expect(beside(saved)).toBeVisible();
        check(true, "the first message turns the page into the chat, with what the form wrote still in it");
      }
    })(),

    (async () => {
      const short = await open(`/studies/${shortStudy}?tab=protocol`, { viewport: { width: 320, height: 256 } });
      await short.getByRole("region", { name: "Conversation" }).waitFor();
      await short.waitForTimeout(300);
      const top = await short.getByRole("region", { name: "Conversation" }).evaluate((el) => el.scrollTop);
      check(top === 0, "a new study opens at its top in a short window");
      const page = await open(undefined, { viewport: { width: 640, height: 360 } });
      await mockChat(page, shortStudy, planned);
      await page.goto(`${base}/studies/${shortStudy}?tab=protocol`);
      const height = await page.getByRole("region", { name: "Conversation" }).evaluate((el) => el.clientHeight / parseFloat(getComputedStyle(document.documentElement).fontSize));
      check(height >= 12, `a short window gives the thread a readable height (${height.toFixed(1)}rem)`);
      await page.getByRole("textbox", { name: "Message the design assistant" }).scrollIntoViewIfNeeded();
      await expect(page.getByRole("textbox", { name: "Message the design assistant" })).toBeInViewport();
      check(true, "the message box can be reached by scrolling the page");
    })(),

    (async () => {
      const page = await open(undefined, { viewport: { width: 320, height: 640 } });
      await mockChat(page, blank, []);
      await page.goto(`${base}/studies/${blank}?tab=protocol`);
      const fits = await page.getByRole("textbox", { name: "Message the design assistant" }).evaluate((el) => {
        const probe = document.createElement("span");
        probe.style.font = getComputedStyle(el).font;
        probe.textContent = el.placeholder;
        document.body.append(probe);
        const width = probe.offsetWidth;
        probe.remove();
        return width <= el.clientWidth;
      });
      check(fits, "the message box hint fits at 320px");
    })(),

    (async () => {
      const id = await study("Chat fixture, failed answer");
      const page = await open();
      const sent = [];
      await mockChat(page, id, [ask("Plan it."), reply("p1", "Who takes part?", [], { questions: [{ ask: "Who takes part?", options: ["Students", "Professional developers"] }] })]);
      await page.route(`**/studies/${id}/conversation/turns/stream`, (route) => {
        sent.push(route.request().postDataJSON());
        return route.fulfill({ status: 503, json: { detail: "The assistant is busy. Try again." } });
      });
      await page.goto(`${base}/studies/${id}?tab=protocol`);
      const composer = page.getByRole("textbox", { name: "Message the design assistant" });
      await composer.fill("half a thought");
      await page.getByRole("button", { name: "Professional developers" }).click();
      const again = page.getByRole("button", { name: "Try again" });
      await again.click();
      await expect.poll(() => sent.length).toBe(2);
      await expect(again).toBeVisible();
      check(sent.every((body) => body.text === "Professional developers") && sent[0].requestId === sent[1].requestId, "Try again resends the answer that failed, not the text in the message box");
      await expect(composer).toHaveValue("half a thought");
      // With nothing half-written, the failed message is in the box and can be edited before it goes again.
      await composer.fill("");
      await page.getByRole("button", { name: "Students" }).click();
      await expect(composer).toHaveValue("Students");
      await composer.fill("Students in their final year");
      await again.click();
      await expect.poll(() => sent.at(-1).text).toBe("Students in their final year");
      check(true, "a failed message edited in the box is sent as edited");
      await expect(composer).toHaveValue("Students in their final year");
      await composer.fill("");
      await again.click();
      await expect.poll(() => sent.length).toBe(5);
      check(sent.at(-1).text === "Students in their final year", "Try again still works after the message box was cleared");
    })(),

    (async () => {
      const id = await study("Chat fixture, answer while offline");
      const page = await open();
      const sent = [];
      await mockChat(page, id, [ask("Plan it."), reply("p1", "Who takes part?", [], { questions: [{ ask: "Who takes part?", options: ["Students", "Professional developers"] }] })]);
      await page.route(`**/studies/${id}/conversation/turns{,/stream}`, (route) => {
        if (route.request().url().endsWith("/stream")) sent.push(route.request().postDataJSON().text);
        return route.abort();
      });
      await page.goto(`${base}/studies/${id}?tab=protocol`);
      const composer = page.getByRole("textbox", { name: "Message the design assistant" });
      await composer.fill("half a thought");
      const offline = (route) => route.abort();
      await page.route(`**/studies/${id}/conversation`, offline);
      await page.getByRole("button", { name: "Professional developers" }).click();
      const again = page.getByRole("button", { name: "Try again" });
      await again.waitFor();
      await page.unroute(`**/studies/${id}/conversation`, offline);
      await again.click();
      await expect(page.getByText("Connected again. Your answer wasn’t sent.").last()).toBeVisible();
      await again.click();
      await expect.poll(() => sent.length).toBe(2);
      check(sent.every((text) => text === "Professional developers"), "an answer lost with the connection is named and can be sent once it is back");
    })(),

    (async () => {
      const name = "Chat fixture, changed";
      const id = await study(name, { apply: true });
      await save(id, name);
      const page = await open(`/studies/${id}?tab=protocol`);
      await expect(page.getByText("Changes not applied", { exact: true }).filter({ visible: true })).toBeVisible();
      await expect(page.getByRole("button", { name: "Review protocol" })).toHaveClass(/control-primary/);
      check(await page.getByText("Applied", { exact: true }).count() === 0, "the protocol opened later still says that changes are not applied");
      await page.getByRole("button", { name: /^(Edit details|Enter protocol details)$/ }).first().click();
      await page.locator("#manual-planned").fill("24");
      await page.getByRole("button", { name: "Save draft" }).click();
      await review(page).getByText("Applied. Nothing has changed since.").waitFor();
      await page.keyboard.press("Escape");
      await expect(page.getByText("Applied", { exact: true }).filter({ visible: true })).toBeVisible();
      check(true, "changing the draft back to the applied protocol clears 'Changes not applied'");
    })(),

    (async () => {
      const name = "Todo app study";
      const id = await study(name);
      await save(id, name, {
        conditions: ["control", "treatment"],
        researchQuestions: ["Does AI help developers finish the TBD items in a TODO list?"],
        taskDescription: "Add a due date to each item in the TODO app, and fix the search box so its placeholder text and {{ name }} disappear on focus.",
      });
      const page = await open();
      await openReview(page, id);
      await expect(review(page).getByRole("button", { name: "Apply protocol" })).not.toHaveAttribute("aria-disabled", "true");
      check(await review(page).getByText(/to fill in before applying/).count() === 0, "a researcher's own words never read as template text, whatever they are");
    })(),

    (async () => {
      const name = "Chat fixture, two groups";
      const id = await fromTemplate("with-and-without-ai", name);
      const page = await open();
      await openReview(page, id);
      const list = review(page).getByRole("group", { name: "2 things to fill in before applying" });
      await expect(list.getByRole("listitem")).toHaveText([/^Task 1 isn’t written yet/, /^Task 2 isn’t written yet/]);
      await expect(review(page).getByRole("button", { name: "Apply protocol" })).toHaveAttribute("aria-disabled", "true");
      await list.getByRole("button", { name: /^Fix: Task 2/ }).click();
      await expect(page.locator("#manual-task-desc-1")).toBeFocused();
      check(true, "every part of a template still to be written is named, and Fix opens it");
      await save(id, name, { taskEdits: [1, 2].map((n) => ({ title: `Task ${n}`, description: `Fix failing parser test ${n}.`, minutes: 20 })) });
      await openReview(page, id);
      await expect(review(page).getByRole("button", { name: "Apply protocol" })).not.toHaveAttribute("aria-disabled", "true");
      check(true, "once they are written, the draft can be applied");
    })(),

    (async () => {
      const name = "Chat fixture, AI rules";
      const conditions = ["Without AI", "With Copilot", "With an agent"];
      const id = await study(name, { fields: { conditions }, apply: true });
      await save(id, name, {
        conditions,
        aiAccess: {
          conditions: {
            "With Copilot": { allowedTools: ["GitHub Copilot"], enforcement: ["none"], verification: ["none"] },
            "Without AI": { allowedTools: [], enforcement: ["instruction", "proctor"], verification: ["screen-recording", "self-report"] },
          },
          deviationStrategy: "exclusion",
        },
      });
      const page = await open(null, { viewport: { width: 320, height: 640 } });
      await openReview(page, id);
      const rules = review(page).getByRole("region", { name: "AI rules" });
      await expect(rules).toContainText("No AI tools");
      await expect(rules).toContainText("AI tools allowed: GitHub Copilot");
      await expect(rules).toContainText("Enforced by instructions to participants and someone in the room or on the call");
      await expect(rules).toContainText(/With an agent\s*No rule set/);
      await expect(rules).toContainText(/Leave their data out\s*StudyLoop doesn’t do this for you/);
      check(!/exclusion|aiAllowed|self-report\b|Verification/.test(await rules.innerText()), "the review says each condition's AI rules in plain words");
      await expect(review(page).getByRole("listitem").filter({ hasText: /^AI rules/ })).toHaveCount(1);
      await expect(review(page).getByText("AI access")).toHaveCount(0);
      check(await review(page).getByText(/Change them in the chat/).count() === 0, "the review never promises that the chat can change what it cannot");
      check(await review(page).getByText(/^Changed since it was applied/).evaluate((el) => el.scrollWidth <= el.parentElement.clientWidth), "on a small phone the review's status wraps instead of running off the edge");
    })(),
  ]);
}
