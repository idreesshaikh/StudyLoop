/* Data: measurements by condition, the sessions behind them and the analysis
 * plan. The server's answers are fixtures routed per page, so each check
 * states exactly what the screen was given. The sessions are in sessions.mjs. */
export default async function data({ base, study, open, check, expect }) {
  const id = await study("Data fixture", { apply: true });
  const conditions = ["Without AI", "With Copilot"];
  const now = new Date().toISOString();
  const participants = Array.from({ length: 12 }, (_, i) => `P${i + 1}`);
  const sessions = participants.map((p, i) => ({
    sessionId: `S-${p}-1`, participantId: p, condition: conditions[i % 2], taskId: "task-a",
    events: 10, metricRows: 0, sourceCounts: { studycode: 6, "task-harness": 4 },
    flaggedEvents: 0, flagKinds: [], missingEvents: p === "P7" ? 2 : 0,
    ended: true, startedAt: "2026-10-05T10:00:00Z", lastReceivedAt: now,
  }));
  sessions.push({ ...sessions[2], sessionId: "S-P3-2", condition: "With Copilot", startedAt: "2026-10-04T10:00:00Z", flaggedEvents: 3, flagKinds: ["task-mismatch"] });
  const status = (over = {}) => ({
    studyId: id, generatedAt: now, conditions, plannedParticipants: 12, plannedSessionsPerParticipant: 1,
    sessions, researchQuestions: [], requiredProducers: ["studycode"],
    producers: { studycode: { source: "studycode", state: "enabled", configured: true, reason: "", executor: "", capabilities: {} } },
    ...over,
  });
  const minutes = [12.5, 20.72, 15.1, 18.4, 9.9, 22.3, 14.2, 17.8, 11.1, 19.6, 13.3, 16.7];
  const outcome = (s, i) => ({
    source: "task-harness", ts: now, sessionId: s.sessionId, participantId: s.participantId, condition: s.condition,
    type: "task_outcome", seq: 1, flags: [], payload: { passed: true, total: 4, firstGreenMs: Math.round(minutes[i % 12] * 60_000) },
  });
  const rows = [
    ...sessions.slice(0, 12).map(outcome),
    // Recorded before the conditions were renamed.
    { ...outcome(sessions[0], 0), sessionId: "S-old-1", participantId: "P1", condition: "no assistant", payload: { passed: true, total: 4, firstGreenMs: 600_000 } },
    { source: "studycode", ts: now, sessionId: "S-P2-1", participantId: "P2", condition: "With Copilot", type: "edit_burst", seq: 2, flags: [], payload: { charsAdded: 300, linesTouched: 5, origin: "ai" } },
  ];
  const protocol = (over = {}) => ({
    protocolVersion: 1, participants: { design: "between", planned: 12, counterbalanced: false }, conditions,
    measures: [{ id: "E1", construct: "Time to first passing test", instrument: "taskHarness", fields: ["task_outcome.firstGreenMs"], analysisRecipe: "mean-comparison" }],
    analysisPlan: [], controlConditions: ["Without AI"], ...over,
  });

  /** Route this study's reads to fixtures. */
  const mock = async (page, { statusDoc = status(), datasetRows = rows, protocolDoc = protocol(), decisions = {}, checks = [] } = {}) => {
    const json = (body) => (route) => route.request().resourceType() === "document" ? route.continue() : route.fulfill({ json: body() });
    await page.route(`**/studies/${id}/status**`, json(() => statusDoc));
    await page.route(`**/studies/${id}/dataset**`, json(() => ({ studyId: id, rows: datasetRows })));
    await page.route(`**/studies/${id}/outcome-checks**`, json(() => ({ outcomes: checks })));
    await page.route(`${base}/studies/${id}/plan`, json(() => ({ plan: null, protocol: protocolDoc, decisions, aiAccessWarnings: [] })));
  };
  const dataPage = async (options, viewport) => {
    const page = await open(undefined, viewport ? { viewport } : {});
    await mock(page, options);
    await page.goto(`${base}/studies/${id}?tab=data`);
    return page;
  };
  const unavailable = (route) => route.request().resourceType() === "document" ? route.continue() : route.fulfill({ status: 503, json: { detail: "The service is restarting. Try again in a moment." } });

  await Promise.all([
    // Ratings and shares are drawn in the data's one colour, each condition by its name.
    (async () => {
      const answer = (s, i) => ({ ...outcome(s, i), type: "fatigue_response", source: "studycode", payload: { value: 2 + (i % 3) } });
      const results = sessions.slice(0, 12).map((s, i) => ({ ...outcome(s, i), payload: { passed: i % 4 !== 0, total: 4 } }));
      const page = await dataPage({ datasetRows: [...results, ...sessions.slice(0, 12).map(answer)] });
      const show = async (name) => {
        await page.getByRole("combobox", { name: "Measure" }).click();
        await page.getByRole("option", { name }).click();
      };
      const painted = (marks) => marks.evaluateAll((all) => all.map((mark) => {
        const { fill, backgroundColor } = getComputedStyle(mark);
        return `${mark.tagName === "rect" ? fill : backgroundColor} ${Math.round(mark.getBoundingClientRect().width)}`;
      }));
      await show("Self-reported fatigue");
      const bars = await painted(page.getByRole("img", { name: /answers per rating, by condition/ }).locator("rect"));
      check(bars.length === 14 && new Set(bars).size === 1 && /^rgb\(\d+, \d+, \d+\) [1-9]/.test(bars[0]) && !bars[0].startsWith("rgb(0, 0, 0)"), `every rating has a bar in each condition, all in one colour (${bars[0]})`);
      await show("Sessions that passed");
      await expect(page.getByRole("listitem").filter({ hasText: "Without AI" }).filter({ hasText: "3 of 6" })).toContainText("50%");
      const [half, full] = await painted(page.getByRole("listitem").filter({ hasText: / of 6/ }).locator("[style]"));
      check(half.split(" ").slice(0, 3).join() === bars[0].split(" ").slice(0, 3).join() && Math.abs(2 * Number(half.split(" ")[3]) - Number(full.split(" ")[3])) <= 2, `a share is a bar as long as it says, in the same colour (${half}, ${full})`);
    })(),

    // Each of a study's own statements is a measure to choose, by its words, on its whole scale.
    (async () => {
      const scale = { min: 1, max: 7, step: 1 };
      const items = [["control", "I felt in control"], ["trust", "I trusted the result"]].map(([key, text]) => ({ id: key, text, scale }));
      const measure = { id: "statements", construct: "agreement with statements", instrument: "statements", fields: items.map((item) => `survey_response.responses.${item.id}`), analysisRecipe: "typed-measures" };
      const answers = sessions.slice(0, 12).map((s, i) => ({ ...outcome(s, i), type: "survey_response", source: "manual", payload: { instrumentId: "statements", responses: { control: 3 + (i % 3), trust: 6 } } }));
      const check1 = { outcome: measure.construct, status: "observed", checkedUnits: 12, observedUnits: 12, pairedParticipants: null, issues: [] };
      const page = await dataPage({ datasetRows: answers, checks: [check1], protocolDoc: protocol({ measures: [measure], instruments: { surveys: [{ id: "statements", items }] } }) });
      const picker = page.getByRole("combobox", { name: "Measure" });
      await expect(picker).toContainText("“I felt in control”");
      await picker.click();
      await page.getByRole("option", { name: "“I trusted the result”" }).click();
      const chart = page.getByRole("img", { name: /^“I trusted the result”: answers per rating/ });
      await expect(chart).toHaveAttribute("aria-label", /Without AI: 0 rated 1, .*, 6 rated 6, 0 rated 7/);
      check(await page.getByText(/Recorded in|is planned/).count() === 0, "each of a study’s own statements has its chart, with the whole scale, and nothing beside it when every session answered");
      const alone = { ...measure, fields: measure.fields.slice(0, 1) };
      const means = answers.map((row, i) => ({ ...row, payload: { instrumentId: "statements", responses: { control: 4 + (i % 4) / 4 } } }));
      const rated = await dataPage({ datasetRows: means, checks: [check1], protocolDoc: protocol({ measures: [alone], instruments: { surveys: [{ id: "statements", timing: "each-picture", items: items.slice(0, 1) }] } }) });
      const values = rated.getByRole("img", { name: /^Agreement with statements by condition/ });
      await expect(values).toHaveAttribute("aria-label", /median 4\.\d/);
      check((await values.locator("text").allTextContents()).slice(0, 7).join("") === "1234567", "ratings after each picture are means, drawn on the statement’s own scale");
    })(),

    // Two factors: a line joins what is compared, never one level of the second factor with the other.
    (async () => {
      const factors = [["Old", "New"], ["Short", "Long"]];
      const four = ["Old + Short", "Old + Long", "New + Short", "New + Long"];
      const people = ["P01", "P02", "P03"];
      const each = people.flatMap((participantId) => four.map((condition, i) => ({ ...sessions[0], participantId, condition, sessionId: `${participantId}-${i}` })));
      const page = await dataPage({
        datasetRows: each.map(outcome),
        statusDoc: status({ conditions: four, sessions: each }),
        protocolDoc: protocol({ conditions: four, factors, participants: { design: "within-subjects", planned: 3, counterbalanced: true } }),
      });
      const chart = page.getByRole("img", { name: /^Time to first passing test by condition/ });
      await expect(chart).toHaveAttribute("aria-label", /Old \+ Short: .*New \+ Short: .*Old \+ Long: .*New \+ Long: /);
      check((await chart.locator(".pair").count()) === 2 * people.length, "two factors: lines join the versions on short pages and on long ones, not short with long");
    })(),

    // What a questionnaire asks and no measure reads can be looked at too: once per person, so not by condition.
    (async () => {
      const items = [{ id: "age", text: "How old are you?", number: { min: 18, unit: "years" } }, { id: "role", text: "What do you do?", options: [{ id: "1", text: "Study" }, { id: "2", text: "Work" }], other: true }, { id: "why", text: "Why did you come?", write: "lines" }];
      const survey = { id: "about", title: "About you", timing: "before-study", scoring: "none", items };
      const answers = sessions.slice(0, 12).map((s, i) => ({ ...outcome(s, i), type: "pre_task_covariate", source: "studytrace-questionnaires", payload: { instrumentId: "about", responses: { age: 20 + i, role: i % 3 ? "1" : "other", why: "Curious" } } }));
      const page = await dataPage({ datasetRows: [...rows, ...answers], protocolDoc: protocol({ participants: { design: "within-subjects", planned: 12, counterbalanced: true }, instruments: { surveys: [survey] } }) });
      const picker = page.getByRole("combobox", { name: "Measure" });
      await picker.click();
      await page.getByRole("option", { name: "“How old are you?”" }).click();
      await expect(page.getByRole("img", { name: /^“How old are you\?”/ })).toHaveAttribute("aria-label", /All participants.*25\.5/);
      await expect(page.getByRole("heading", { name: "Not a planned measure" })).toBeVisible();
      await picker.click();
      await page.getByRole("option", { name: "“What do you do?”" }).click();
      await expect(page.getByRole("listitem").filter({ hasText: "Study" }).filter({ hasText: "8 of 12" })).toContainText("66.7%");
      await expect(page.getByText("All participants", { exact: true })).toHaveCount(1); // over all the answers, not over each
      await expect(page.getByText("Other", { exact: true })).toBeVisible();
      check(true, "a question that belongs to no measure has its chart, of all participants together");
      await picker.click();
      await page.getByRole("option", { name: "“Why did you come?”" }).click();
      await expect(page.getByRole("row").filter({ hasText: "Curious" })).toHaveCount(12);
      check(true, "what people wrote can be read, one answer under the other");
    })(),

    // With one condition the study asks for a relation: it is drawn first, and people can be divided by where they were.
    (async () => {
      const scale = { min: 1, max: 5, step: 1 };
      const survey = { id: "about", version: "1.0", title: "About you", timing: "before-study", scoring: "none", items: [{ id: "trust", text: "I trust it", scale }] };
      const one = sessions.slice(0, 12).map((s) => ({ ...s, condition: "Everyone" }));
      const measured = one.flatMap((s, i) => [
        { ...outcome(s, i), type: "pre_task_covariate", source: "studytrace-questionnaires", payload: { instrumentId: "about", responses: { trust: 1 + (i % 5) } } },
        outcome(s, i),
        { ...outcome(s, i), source: "metrics", type: "session", payload: { place: i < 7 ? "Hamburg" : "Christchurch", durationMinutes: 30 } },
      ]);
      const relation = protocol({
        conditions: ["Everyone"], controlConditions: [], mainMeasure: "E1", analysisPlan: [{ rq: "RQ1", recipes: ["correlation"] }], instruments: { surveys: [survey] },
        measures: [...protocol().measures, { id: "trust", construct: "trust", instrument: "about", fields: ["pre_task_covariate.responses.trust"], analysisRecipe: "typed-measures" }],
      });
      const page = await dataPage({ statusDoc: status({ conditions: ["Everyone"], sessions: one }), datasetRows: measured, protocolDoc: relation });
      const shown = page.getByRole("combobox", { name: "Shown" });
      await expect(shown).toContainText("With Time to first passing test");
      await expect(page.getByText("Each point is one participant. 12 people have both values.")).toBeVisible();
      await expect(page.locator('svg[role="img"] circle[fill="var(--series)"]')).toHaveCount(12);
      const at = await shown.boundingBox();
      await shown.click();
      await page.getByRole("option", { name: "By place" }).click();
      await expect(page.getByText("Hamburg", { exact: true }).first()).toBeVisible();
      await expect(page.getByText("Christchurch", { exact: true }).first()).toBeVisible();
      const after = await shown.boundingBox();
      check(at.x === after.x && at.y === after.y, "a relation is drawn as a point for each person, and the same people can be divided by place without anything moving");
    })(),

    // Of two answers, the share of the second is compared.
    (async () => {
      const item = { id: "send", text: "Would you send it?", scale: { min: 0, max: 1, step: 1, lowLabel: "No", highLabel: "Of course" } };
      const measure = { id: "statements", construct: "answers to own questions", instrument: "statements", fields: ["survey_response.responses.send"], analysisRecipe: "typed-measures" };
      const answers = sessions.slice(0, 12).map((s, i) => ({ ...outcome(s, i), type: "survey_response", source: "manual", payload: { instrumentId: "statements", responses: { send: i % 4 ? 1 : 0 } } }));
      const page = await dataPage({ datasetRows: answers, protocolDoc: protocol({ measures: [measure], instruments: { surveys: [{ id: "statements", items: [item] }] } }) });
      const bar = page.getByRole("listitem").filter({ hasText: "Without AI" }).filter({ hasText: "3 of 6" });
      await expect(bar).toContainText("50%");
      await expect(page.getByText("Of course", { exact: true })).toBeVisible();
      await expect(page.getByText("No", { exact: true })).toHaveCount(0);
      check(true, "a question with two answers shows the share of the second in each condition, in the study’s words");
    })(),

    // A questionnaire's named scores and numbers are worked out from its answers, whichever tool sent them.
    (async () => {
      const agree = { min: 1, max: 5, lowLabel: "No", highLabel: "Yes" };
      const survey = {
        id: "about", version: "1.0", title: "About you", timing: "before-study", scoring: "scales",
        items: [
          { id: "years", text: "Years of programming", number: { min: 0, unit: "years" } },
          { id: "learn", text: "Do you agree?", scale: agree, rows: [{ id: "tries", text: "I try things out" }, { id: "reads", text: "I read first", reverse: true }] },
        ],
        scales: [{ id: "trying", label: "Trying things out", items: ["tries", "reads"] }],
      };
      const measures = [["about-trying", "About you: Trying things out", "scoreGroups.trying"], ["about_years", "About you: Years", "responses.years"]]
        .map(([measure, construct, field]) => ({ id: measure, construct, instrument: "about", fields: [`pre_task_covariate.${field}`], analysisRecipe: "typed-measures" }));
      const answers = sessions.slice(0, 12).map((s, i) => ({ ...outcome(s, i), type: "pre_task_covariate", source: "studytrace-questionnaires", payload: { instrumentId: "about", responses: { years: 7, tries: 5, reads: 2 } } }));
      const elsewhere = { ...answers[0], payload: { instrumentId: "other", responses: { years: 50 } } };
      const page = await dataPage({ datasetRows: [...answers, elsewhere], protocolDoc: protocol({ measures, instruments: { surveys: [survey] } }) });
      await expect(page.getByText("The mean of 2 answers from 1 to 5.")).toBeVisible();
      await page.getByRole("radio", { name: "Table" }).click();
      await expect(page.getByRole("region", { name: "Measurements", exact: true }).getByText("4.5", { exact: true }).first()).toBeVisible();
      await page.getByRole("combobox", { name: "Measure" }).click();
      await page.getByRole("option", { name: "About you: Years" }).click();
      const table = page.getByRole("region", { name: "Measurements", exact: true });
      await expect(table.getByRole("columnheader", { name: /Years/ }).first()).toBeVisible();
      check((await table.getByText("50", { exact: true }).count()) === 0, "a questionnaire's scores and numbers are drawn from its own answers");
    })(),

    // What the researcher entered is a number on its own scale, and a correction replaces what it corrects.
    (async () => {
      const item = { id: "errors", text: "Errors", scale: { min: 0, max: 100000, step: 0.01, lowLabel: "Lowest", highLabel: "Highest" } };
      const measure = { id: "results-errors", construct: "Errors", instrument: "results", fields: ["survey_response.responses.errors"], analysisRecipe: "typed-measures" };
      const entered = (s, i, errors, seq) => ({ ...outcome(s, i), type: "survey_response", source: "studytrace-questionnaires", seq, payload: { instrumentId: "results", responses: { errors } } });
      const rows = sessions.slice(0, 12).flatMap((s, i) => [entered(s, i, 90000, 0), entered(s, i, 1 + (i % 4), 1)]);
      const page = await dataPage({ datasetRows: rows, protocolDoc: protocol({ measures: [measure], instruments: { surveys: [{ id: "results", answeredBy: "researcher", items: [item] }] } }) });
      const chart = page.getByRole("img", { name: /^Errors by condition/ });
      await expect(chart).toHaveAttribute("aria-label", /Without AI: 6 values, median 2;/);
      await expect(chart).not.toHaveAttribute("aria-label", /90,000/);
      check(true, "a number the researcher corrected counts once, on an axis that fits what was entered");
    })(),

    // What counts is decided in Run; Data says how many sessions are left out, and changing the view moves nothing.
    (async () => {
      const decision = (over) => ({ pilot: false, decision: "undecided", reason: "", decidedBy: "local", updatedAt: now, ...over });
      const page = await dataPage({ decisions: { "S-P1-1": decision({ pilot: true }), "S-P2-1": decision({ decision: "exclude" }), "S-P4-1": decision({ decision: "include" }) } });
      await expect(page.getByText("1 pilot and 1 excluded session are left out.")).toBeVisible();
      check(true, "Data says how many sessions are left out of the comparison, and why");
      const plan = page.getByRole("heading", { name: "Analysis plan" });
      await expect(plan).toBeVisible();
      const top = async () => Math.round((await plan.boundingBox()).y);
      const before = await top();
      await page.getByRole("radiogroup", { name: "Show measurements as" }).getByRole("radio", { name: "Table" }).click();
      check((await top()) === before, "the table takes the chart's place, so nothing below it moves");
      await page.getByRole("link", { name: "Change this in Run" }).click();
      await expect(page).toHaveURL(/tab=run/);
      check(true, "Data leads to Run, where a session is included or left out");
    })(),

    // Results come when they are asked for, in the row of their question, and move nothing above them.
    (async () => {
      const page = await dataPage();
      const row = { rq: "RQ-1", measure: "overall workload", test: "Wilcoxon signed-rank (exact, two-sided)", finding: "Higher in With Copilot", p_value: "0.03125", effect_name: "rank-biserial r", effect: "-1.0", people: "6 in both conditions", order_adjusted_p_value: "0.1", note: "" };
      const plan = (recipe, over) => ({ rq: "RQ-1", question: "Does Copilot help?", recipe, outcomes: ["overall workload"], test: "Wilcoxon signed-rank test (two-sided)", effect: "Rank-biserial correlation", interval: "Not computed", correction: "None", ...over });
      let asked = 0;
      let broken = true;
      await page.route(`**/studies/${id}/analysis-plan`, (route) => route.fulfill({ json: [plan("typed-measures"), plan("typed-measures", { outcomes: ["Finished?"], test: "McNemar's exact test (two-sided)" }), plan("gaze-by-condition", { outcomes: ["fixation duration", "gaze on code"] })] }));
      await page.route(`**/studies/${id}/results`, (route) => {
        asked += 1;
        return broken ? unavailable(route) : route.fulfill({ json: [{ ...row, recipe: "typed-measures" }, { ...row, recipe: "typed-measures", measure: "Finished?", test: "", note: "No values yet." }, { ...row, recipe: "gaze-by-condition", measure: "fixation duration", test: "", note: "Nobody has a value in both conditions." }, { ...row, recipe: "gaze-by-condition", measure: "gaze on code", finding: "Higher in Chat than in Agent", p_unadjusted: "0.01" }] });
      });
      await page.reload();
      const section = page.getByRole("region", { name: "Analysis plan" }).first();
      await expect(section).toContainText("13 of 12 planned sessions.");
      await expect(section.getByRole("rowheader", { name: "Does Copilot help?" })).toHaveCount(1);
      check(asked === 0 && !(await section.innerText()).includes("p = "), "no result is computed or shown before someone asks");
      const table = section.getByRole("table");
      // Within the section: pressing the button scrolls the page to it.
      const top = async () => {
        const { y: from } = await section.boundingBox();
        return JSON.stringify([await table.boundingBox(), await section.getByRole("button").boundingBox()].map(({ x, y, width }) => [x, y - from, width].map(Math.round)));
      };
      const before = await top();
      await section.getByRole("button", { name: "Show results" }).click();
      await expect(section.getByRole("alert")).toContainText("The analysis didn’t run.");
      check((await top()) === before, "a failure stands where the note was and moves nothing");
      broken = false;
      await section.getByRole("button", { name: "Show results" }).click();
      await expect(table).toContainText("Higher in With Copilot, p = 0.031");
      await expect(table).toContainText("Rank-biserial r 1.00, 6 in both conditions. As a check, adjusted for session order: p = 0.100.");
      const finished = table.getByRole("row", { name: /^Finished\?/ });
      await expect(finished).toContainText("McNemar’s exact test (two-sided)");
      await expect(finished).toContainText("No values yet.");
      await expect(finished).not.toContainText("p = ");
      await expect(table.getByRole("row", { name: /^Fixation duration/ })).toContainText("Nobody has a value in both conditions.");
      await expect(table.getByRole("row", { name: /^Gaze on code/ })).toContainText("Higher in Chat than in Agent, p = 0.031");
      await expect(table).toContainText("p = 0.010 uncorrected");
      check(true, "each measure has its result beside it, a pair of several conditions with both p-values");
      await expect(section.getByRole("button", { name: "Update results" })).toBeVisible();
      check((await top()) === before, "results fill their column; the table and its button stay in place");
      await expect(section).not.toContainText("Out of date");
      await page.unroute(`${base}/studies/${id}/plan`);
      await page.route(`${base}/studies/${id}/plan`, (route) => route.request().resourceType() === "document" ? route.continue()
        : route.fulfill({ json: { plan: null, protocol: protocol(), decisions: { "S-P1-1": { pilot: false, decision: "exclude", reason: "Withdrew" } }, aiAccessWarnings: [] } }));
      await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
      await expect(section).toContainText("Out of date. The study’s data changed after these results.");
      check((await top()) === before, "results from before a session was left out are said to be out of date, in place");
    })(),

    // Pass rates count one result per session, its last run that ran tests, as the analysis does.
    (async () => {
      const run = (session, ts, passed, total = 4) => ({ ...outcome(session, 0), ts, payload: { passed, total, firstGreenMs: 60_000 } });
      const page = await dataPage({
        datasetRows: [
          run(sessions[0], "2026-10-05T10:00:00Z", false),
          run(sessions[0], "2026-10-05T10:05:00Z", true),
          run(sessions[1], "2026-10-05T10:00:00Z", true),
          run(sessions[1], "2026-10-05T10:10:00Z", false, 0),
        ],
      });
      const measurements = page.getByRole("region", { name: "Measurements", exact: true });
      await measurements.getByRole("combobox", { name: "Measure", exact: true }).click();
      await page.getByRole("option", { name: /^Sessions that passed/ }).click();
      await measurements.getByRole("radio", { name: "Table", exact: true }).click();
      const table = measurements.getByRole("table", { name: "Sessions that passed by condition" });
      await expect(table.getByRole("row", { name: /^Without AI/ })).toContainText("100% (1)");
      await expect(table.getByRole("row", { name: /^With Copilot/ })).toContainText("100% (1)");
      check(
        (await table.getByRole("row", { name: /^Without AI/ }).getByRole("cell").last().textContent()) === "1",
        "a session's pass is its last run that ran tests, one result per session",
      );
      await page.reload();
      await expect(measurements.getByRole("table", { name: "Sessions that passed by condition" })).toBeVisible();
      check(new URL(page.url()).searchParams.get("tab") === "data", "the chosen measure and table view survive a reload, with the section kept");
    })(),

    (async () => {
      const page = await dataPage();
      const chart = page.getByRole("img", { name: /^Time to first passing test/ });
      await expect(chart).toBeVisible();
      await page.route(`**/studies/${id}/status**`, unavailable);
      await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
      await expect(page.getByText(/Couldn’t refresh\. Showing data from \d/)).toBeVisible();
      check(await chart.isVisible(), "a failed refresh keeps the chart on screen and says when it is from");
      await page.unroute(`**/studies/${id}/status**`, unavailable);
      await page.getByRole("button", { name: "Try again" }).click();
      await expect(page.getByText(/Couldn’t refresh/)).toHaveCount(0);
      await expect(page.getByRole("heading", { name: "Measurements" })).toBeFocused();
      check(true, "Try again recovers and leaves focus on the page's heading");
    })(),

    (async () => {
      const page = await open();
      await mock(page);
      await page.route(`**/studies/${id}/status**`, unavailable);
      await page.goto(`${base}/studies/${id}?tab=data`);
      const alert = page.getByRole("alert").filter({ hasText: "couldn’t be loaded" });
      await expect(alert).toContainText("The service is restarting.");
      check(await page.getByRole("heading", { name: "Measurements" }).isVisible(), "a first-load failure keeps the heading and explains itself");
      await page.unroute(`**/studies/${id}/status**`, unavailable);
      await alert.getByRole("button", { name: "Try again" }).click();
      await expect(page.getByRole("img", { name: /^Time to first passing test/ })).toBeVisible();
      check(true, "a first-load failure recovers with Try again");
    })(),

    (async () => {
      const page = await dataPage();
      const measure = page.getByRole("combobox", { name: "Measure" });
      await expect(measure).toHaveText(/Time to first passing test/);
      await expect(page.getByText(/no longer in the protocol: “no assistant”/)).toBeVisible();
      check(true, "conditions recorded under an old name are still shown, with a note");
      const hit = page.locator("svg[aria-label^='Time to first passing test'] circle[fill='transparent']").first();
      await hit.hover();
      const tip = page.locator(".fixed.z-50").filter({ hasText: "min" });
      await expect(tip).toBeVisible();
      await page.keyboard.press("Escape");
      await expect(tip).toHaveCount(0);
      check(true, "a point's details open on hover and close with Escape");
      await page.getByRole("radiogroup", { name: "Show measurements as" }).getByRole("radio", { name: "Table" }).click();
      const every = page.getByRole("table").filter({ has: page.locator("caption", { hasText: "Every value" }) });
      await expect(every.getByRole("row", { name: /^P2 With Copilot 20\.7$/ })).toBeVisible();
      check(true, "every value is in a table with its participant, to three digits");
      await measure.click();
      await expect(page.getByRole("option", { name: /^Added characters by edit pattern/ })).toBeVisible();
      check(await page.getByRole("option", { name: /authorship|AI vs human/i }).count() === 0, "no measure claims to show who wrote the code");
      await expect(page.getByRole("option").first()).toHaveText("Time to first passing test");
      check(true, "the protocol's measures come first in the menu");
    })(),

    (async () => {
      const chart = (page) => page.locator("svg[aria-label^='Time to first passing test']");
      const own = await dataPage();
      await expect(chart(own).locator("circle[fill='transparent']")).toHaveCount(13);
      check(await chart(own).locator(".pair").count() === 0, "people who worked in one condition each are not joined by lines");
      const both = sessions.slice(0, 12).map((s, i) => ({ ...outcome(s, i), participantId: `P${Math.floor(i / 2) + 1}` }));
      const page = await dataPage({ datasetRows: both });
      await expect(chart(page).locator(".pair")).toHaveCount(6);
      check(await page.getByText("Each thin line is one participant.").isVisible(), "whoever worked in both conditions has one line between their values");
      await chart(page).locator(".pair").last().hover();
      const tip = page.locator(".fixed.z-50");
      await expect(tip).toContainText(/P6Without AI: 13\.3 min.*With Copilot: 16\.7 min/);
      check(true, "the line names the participant and both values");
      const inside = await chart(page).evaluate((svg) => { const box = svg.getBoundingClientRect(); return [...svg.querySelectorAll("rect, line")].every((mark) => { const m = mark.getBoundingClientRect(); return m.left >= box.left - 1 && m.right <= box.right + 1; }); });
      check(inside, "medians and boxes beside the lines stay inside the plot");
      const twice = await dataPage({ datasetRows: [...both, { ...both[0], sessionId: "S-P1-9" }] });
      await expect(chart(twice).locator("circle[fill='transparent']")).toHaveCount(13);
      check(await chart(twice).locator(".pair").count() === 0, "someone with two values in a condition can’t be one line, so nobody is joined");
    })(),

    (async () => {
      const big = Array.from({ length: 200_000 }, (_, i) => ({ source: "studycode", ts: now, sessionId: `S-P${(i % 12) + 1}-1`, participantId: `P${(i % 12) + 1}`, condition: conditions[i % 2], type: "edit_burst", seq: i, flags: [], payload: { linesTouched: (i * 7) % 40, charsAdded: 10, origin: "human" } }));
      const page = await dataPage({ datasetRows: big });
      const errors = [];
      page.on("pageerror", (e) => errors.push(e.message));
      await page.getByRole("combobox", { name: "Measure" }).click();
      await page.getByRole("option", { name: /^Lines per edit/ }).click();
      await expect(page.getByText(/evenly sampled/)).toBeVisible({ timeout: 20_000 });
      check(errors.length === 0 && await page.getByRole("heading", { name: "Measurements" }).isVisible(), "200,000 observations draw a stated sample instead of crashing");
    })(),

    (async () => {
      const page = await dataPage(undefined, { width: 320, height: 640 });
      const svg = page.locator("svg[aria-label^='Time to first passing test']");
      await svg.scrollIntoViewIfNeeded();
      const drawn = await svg.evaluate((element) => ({ box: element.getBoundingClientRect().width, view: element.viewBox.baseVal.width, font: parseFloat(getComputedStyle(element.querySelector("text")).fontSize) }));
      check(Math.abs(drawn.box - drawn.view) < 1 && drawn.font >= 12, `at 320px the chart draws at its own width with readable text (${drawn.font}px)`);
      const wide = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1);
      check(!wide, "Data never scrolls sideways at 320px");
    })(),

    (async () => {
      const page = await dataPage({ checks: [{ outcome: "Time to first passing test", producer: "task-harness", status: "incomplete", checkedUnits: 13, observedUnits: 11, pairedParticipants: null,
        issues: [{ code: "no-passing-run", message: "The tests never all passed.", action: "Keep the session.", units: 1, sessionIds: ["S-P7-1"] },
          { code: "sequence", message: "Some events never arrived.", action: "Review the session before you count it.", units: 7, sessionIds: ["S-P3-2"] }] }] });
      const beside = page.getByRole("region", { name: "Recorded in 11 of 13 sessions" });
      await expect(beside.getByRole("link", { name: "P7", exact: true })).toBeVisible();
      await expect(beside).toContainText("P3, session 1and 6 more");
      check(true, "beside the chart are the sessions that aren’t complete, numbered as in Run");
      const plan = page.getByRole("heading", { name: "Analysis plan" });
      await expect(plan).toBeVisible();
      const { y } = await plan.boundingBox();
      await page.getByRole("combobox", { name: "Measure" }).click();
      await page.getByRole("option", { name: /^Lines per edit/ }).click();
      await expect(page.getByRole("region", { name: "Not a planned measure" })).toContainText("exploratory");
      check(true, "a measure outside the protocol is called exploratory");
      check((await plan.boundingBox()).y === y, "choosing another measure moves nothing below the chart");
      await page.getByRole("combobox", { name: "Measure" }).click();
      await page.getByRole("option", { name: /^Time to first passing test/ }).click();
      await beside.getByRole("link", { name: "P3, session 1" }).click();
      await expect(page.getByRole("list", { name: "Sessions", exact: true }).locator("[aria-current]")).toHaveText(/^P3 ?Session 1/);
      await expect(page).toHaveURL(/tab=run$/);
      check(true, "a session named in Data opens in Run");
    })(),

    (async () => {
      const page = await dataPage({ checks: [{ outcome: "Time to first passing test", producer: "studygaze", status: "not-observed", checkedUnits: 0, observedUnits: 0, pairedParticipants: null, issues: [] }] });
      await expect(page.getByRole("region", { name: "No StudyGaze sessions yet" })).toContainText("Import its sessions in Run");
      check(true, "beside recorded sessions, a measure nobody recorded names the recorder that is missing");
    })(),
  ]);
}
