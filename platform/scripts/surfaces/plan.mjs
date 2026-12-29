/* Plan: number entry, the answer, validation, kept typing, failures, the
 * power curve on a phone, and the non-compliance tool. */
const INPUTS = {
  design: "within-subjects",
  test: "wilcoxon",
  distribution: "normal",
  effect: 5,
  sd: 10,
  alpha: 0.05,
  target_power: 0.8,
  dropout: 0,
  covariate_correlation: 0,
  period_effect: 0,
  order_effect: 0,
  counterbalanced: true,
  planned_n: 24,
  max_n: 1000,
  simulations: 1000,
  seed: 20261007,
  ordinal_levels: 7,
};
/** A saved plan as the server returns it: 34 to recruit, and 63% for those who
 * complete of the 24 the protocol plans. */
const planFor = (request, recruited = 24) => {
  const inputs = { ...request, planned_n: Math.floor(recruited * (1 - request.dropout)) };
  return {
    inputs,
    basis: "assumptions",
    method: "simulation",
    effectUnits: "outcome units",
    required: { nPerArm: 30, totalN: 30, recruitPerArm: 34, recruitTotal: 34, power: 0.81, ci: [0.78, 0.84] },
    requiredWithheld: null,
    plannedPower: { recruited, totalN: inputs.planned_n, nPerArm: inputs.planned_n, power: 0.63, ci: [0.6, 0.66] },
    curve: [4, 8, 12, 16, 20, 24, 30, 40, 60, 100, 200, 400].map((n) => ({
      totalN: n,
      nPerArm: n,
      power: n === 24 ? 0.63 : n === 30 ? 0.81 : Math.min(0.999, n / 37),
      ci: null,
    })),
    sensitivity: [{ totalN: 12, smallestDetectableEffect: 8.9 }],
    warnings: ["A plan based on assumptions is a hypothesis, not evidence."],
    nullPower: null,
    planId: 990001,
    createdAt: new Date().toISOString(),
    stale: false,
    measureId: inputs.measure_id,
    protocol: { protocolHash: "fixture", protocolVersion: 6 },
  };
};

export default async function plan({ base, study, open, place, shot, check, expect }) {
  const within = await study("Plan fixture, within", { apply: true });
  const between = await study("Plan fixture, separate groups", {
    apply: true,
    fields: { design: "between-subjects", counterbalanced: false },
  });
  const url = (id) => `/studies/${id}?tab=plan`;
  const planPath = (id) => `${base}/studies/${id}/plan`;
  /* Serve a saved plan on load and answer a calculation without simulating. */
  const withPlan = async (page, id, { saved = true, plan = (inputs) => planFor(inputs) } = {}) => {
    const posted = [];
    await page.route(planPath(id), async (route) => {
      if (route.request().method() === "POST") {
        const body = route.request().postDataJSON();
        posted.push(body);
        return route.fulfill({ json: planFor(body) });
      }
      const response = await route.fetch();
      const doc = await response.json();
      const measure = doc.protocol.measures.find((m) => typeof m === "object");
      // As the server does, a plan calculated here is the saved one from then on.
      if (posted.length) doc.plans = [planFor(posted.at(-1))];
      else if (saved) doc.plans = [plan({ ...INPUTS, measure_id: measure.id })];
      return route.fulfill({ response, json: doc });
    });
    return posted;
  };

  await Promise.all([
    (async () => {
      const page = await open();
      const posted = await withPlan(page, within, { saved: false });
      await page.goto(base + url(within));
      const effect = page.getByRole("spinbutton", { name: "Effect to detect" });
      const spread = page.getByRole("spinbutton", { name: "SD of differences" });
      await expect(effect).toHaveValue("");
      await expect(spread).toHaveValue("");
      await page.getByRole("button", { name: "Calculate and save plan" }).click();
      await expect(effect).toBeFocused();
      await expect(page.getByText("Enter a number.", { exact: true })).toHaveCount(2);
      check(posted.length === 0, "a new plan has no effect and no spread, and asks for both");
      await spread.fill("10");
      const keys = async (field, text) => {
        await field.fill("");
        const seen = [];
        for (const key of text) {
          await field.press(key === "-" ? "Minus" : key === "," ? "Comma" : key === "." ? "Period" : key);
          seen.push(await field.inputValue());
        }
        return seen.join(" | ");
      };
      check((await keys(effect, "0.05")) === "0 | 0. | 0.0 | 0.05", "0.05 survives every keystroke");
      check((await keys(effect, ".05")) === ". | .0 | .05", ".05 survives every keystroke");
      check((await keys(effect, "0,0125")) === "0 | 0, | 0,0 | 0,01 | 0,012 | 0,0125", "a comma works as the decimal separator");
      await page.getByRole("button", { name: "More…" }).click();
      const period = page.getByRole("spinbutton", { name: "Period effect" });
      check((await keys(period, "-0.5")) === "- | -0 | -0. | -0.5", "-0.5 keeps its sign while typed");
      await period.fill("0");
      await page.getByRole("spinbutton", { name: "Significance level" }).fill("1");
      await page.getByRole("button", { name: "Done" }).click();
      await keys(page.getByRole("spinbutton", { name: "Expected dropout" }), "7.5");
      const power = page.getByRole("spinbutton", { name: "Target power" });
      await power.press("ArrowUp");
      check((await power.inputValue()) === "81", "arrow keys step a number field");
      await page.getByRole("button", { name: "Calculate and save plan" }).click();
      await expect(page.getByRole("heading", { name: "Recruit 34 participants" })).toBeVisible();
      const body = posted.at(-1);
      check(
        body.effect === 0.0125 && body.alpha === 0.01 && body.dropout === 0.075 && body.target_power === 0.81,
        `the server receives the typed numbers as fractions (${JSON.stringify([body.effect, body.alpha, body.dropout, body.target_power])})`,
      );
      check(!("planned_n" in body) && (await page.getByRole("spinbutton", { name: "Planned participants" }).count()) === 0, "the planned number is the protocol's: it isn't asked for or sent");
      await expect(page.getByText("Your protocol plans to recruit 24, which gives 63% power, below the 81% target.")).toBeVisible();
      await expect(page.getByRole("link", { name: "Change this number" })).toBeVisible();
      await expect(page.getByRole("img", { name: /^Power curve: target 81%, 22 expected to complete/ })).toContainText("22 complete: 63%");
      await expect(page.locator(".text-critical", { hasText: "below the 81% target" })).toBeVisible();
      check(true, "the answer leads, with the power at the planned number and a verdict in words");
      const focused = await page.evaluate(() => document.activeElement?.textContent ?? "");
      check(/Calculate and save plan|Recruit 34 participants/.test(focused), `focus stays on Calculate or moves to the answer, never to the page (${focused.slice(0, 40)})`);
      // What to change in the protocol is one press away.
      const form = page.getByRole("dialog", { name: "Protocol details" });
      const section = form.getByRole("navigation", { name: "Sections" }).locator("[aria-current]");
      for (const [link, field, name] of [["Change this number", "#manual-planned", "Participants"], ["Edit AI rules", "#manual-h-rules", "AI rules"]]) {
        await page.getByRole("link", { name: link }).click();
        await expect(page.locator(field)).toBeFocused();
        await expect(section).toHaveText(name);
        check(!page.url().includes("edit="), `${link} opens the protocol form there, once`);
        await form.getByRole("button", { name: "Cancel" }).click();
        await page.getByRole("button", { name: "Plan", exact: true }).click();
      }
    })(),

    (async () => {
      const page = await open();
      const posted = await withPlan(page, within);
      await page.goto(base + url(within));
      const effect = page.getByRole("spinbutton", { name: "Effect to detect" });
      await effect.fill("6");
      await effect.press("Enter");
      await expect.poll(() => posted.length).toBe(1);
      await expect(page.getByRole("heading", { name: "Recruit 34 participants" })).toBeInViewport();
      await expect(effect).toBeFocused();
      check(true, "on a wide window the answer is beside the form and Enter keeps focus in the field");
      check((JSON.parse(await place(page.getByRole("button", { name: "Calculate and save plan" }))).y ?? 0) < 700, "the button that calculates is in view on a laptop");
      await page.getByRole("button", { name: "More…" }).click();
      await page.getByRole("spinbutton", { name: "Simulation runs" }).fill("50000");
      await page.getByRole("button", { name: "Done" }).click();
      await page.getByRole("button", { name: "Calculate and save plan" }).click();
      const runs = page.getByRole("spinbutton", { name: "Simulation runs" });
      await expect(runs).toBeFocused();
      await expect(runs).toHaveAttribute("aria-invalid", "true");
      await expect(page.getByText("Enter a whole number from 200 to 10,000.")).toBeVisible();
      check(posted.length === 1, "an invalid value in the closed section opens it, focuses the field and sends nothing");
      await runs.fill("1000");
      await expect(page.getByText("Enter a whole number from 200 to 10,000.")).toHaveCount(0);
      check(true, "the error clears once the value is fixed");
      await page.getByRole("button", { name: "Done" }).click();
      await effect.fill("7");
      const changed = "The effect to detect changed from 6 min to 7 min since this plan was calculated.";
      await expect(page.getByText(changed)).toBeVisible();
      await page.getByRole("button", { name: "Run", exact: true }).click();
      await expect(page.getByRole("button", { name: /Create (participant )?links/ }).first()).toBeVisible();
      await page.getByRole("button", { name: "Protocol", exact: true }).click();
      await page.getByRole("button", { name: "Plan", exact: true }).click();
      await page.waitForLoadState("networkidle");
      check((await effect.inputValue()) === "7", "typed assumptions survive a section switch and the refresh on return");
      await expect(page.getByText(changed)).toBeVisible();
      check(true, "a stale answer says what changed");
    })(),

    (async () => {
      const page = await open();
      let fail = true;
      await page.route(planPath(within), (route) =>
        fail ? route.fulfill({ status: 503, contentType: "text/html", body: "Service Unavailable" }) : route.continue(),
      );
      await page.goto(base + url(within));
      const alert = page.getByRole("alert");
      await expect(alert).toContainText("The plan couldn’t be loaded.");
      check(!/Service Unavailable|503/.test(await alert.innerText()), "a load failure is a sentence");
      check((await page.getByRole("link", { name: /Open Protocol/ }).count()) === 0, "a failure with a protocol never sends the researcher back to the protocol");
      fail = false;
      await page.getByRole("button", { name: "Try again" }).click();
      await expect(page.getByRole("spinbutton", { name: "Effect to detect" })).toBeVisible();
      check(true, "Try again recovers the plan");
      fail = true;
      await page.getByRole("spinbutton", { name: "Effect to detect" }).fill("6");
      await page.getByRole("button", { name: "Run", exact: true }).click();
      await expect(page.getByRole("button", { name: /Create (participant )?links/ }).first()).toBeVisible();
      const refreshed = page.waitForResponse(planPath(within));
      await page.getByRole("button", { name: "Protocol", exact: true }).click();
      await page.getByRole("button", { name: "Plan", exact: true }).click();
      await refreshed;
      await expect(page.getByRole("alert").filter({ hasText: "Couldn’t refresh the plan." })).toBeVisible();
      check((await page.getByRole("spinbutton", { name: "Effect to detect" }).inputValue()) === "6", "a failed refresh keeps the form and what was typed");
    })(),

    (async () => {
      const page = await open(undefined, { viewport: { width: 320, height: 640 } });
      await withPlan(page, within);
      await page.goto(base + url(within));
      const svg = page.getByRole("img", { name: /^Power curve/ });
      await expect(svg).toBeVisible();
      const sizes = await svg.evaluate((el) => ({
        scale: el.getBoundingClientRect().width / el.viewBox.baseVal.width,
        font: Math.min(...[...el.querySelectorAll("text")].map((t) => parseFloat(getComputedStyle(t).fontSize))),
        page: document.documentElement.scrollWidth <= innerWidth,
      }));
      check(Math.abs(sizes.scale - 1) < 0.01 && sizes.font >= 11 && sizes.page, `the curve is drawn at 320px with readable text (${sizes.font}px)`);
      await page.getByRole("radio", { name: "Table" }).click();
      const table = page.getByRole("table", { name: "Estimated power by number of complete participants" });
      await expect(table.getByRole("rowheader", { name: "24 (expected to complete)" })).toBeVisible();
      check(true, "the curve has a captioned table that marks the planned number");

      await page.getByRole("spinbutton", { name: "Effect to detect" }).fill("6");
      await page.getByRole("button", { name: "Calculate and save plan" }).click();
      await expect(page.getByRole("heading", { name: "Recruit 34 participants" })).toBeFocused();
      check(true, "on a phone, focus moves to the new answer");
      check((await page.getByRole("button", { name: "Non-compliance sensitivity" }).count()) === 0, "non-compliance is not offered to a within-subjects study");
    })(),
    // One number has one meaning, in every language's way of grouping digits.
    ...[["en-US", "1,500", 1500, "3.5", 3.5], ["de-DE", "1.500", 1500, "3,5", 3.5], ["de-DE", "1,500", 1.5, "3", 3]].map(async ([locale, typed, meant, sd, sdMeant]) => {
      const page = await open(undefined, { locale });
      const posted = await withPlan(page, within);
      await page.goto(base + url(within));
      await page.getByRole("spinbutton", { name: "SD of differences" }).fill(sd);
      const effect = page.getByRole("spinbutton", { name: "Effect to detect" });
      await effect.fill(typed);
      await effect.press("Enter");
      await expect.poll(() => posted.length).toBe(1);
      check(posted[0].effect === meant && posted[0].sd === sdMeant, `"${typed}" means ${meant} in ${locale} (${posted[0].effect})`);
    }),

    // A plan saved before the protocol's number was told apart from who completes.
    (async () => {
      const page = await open();
      await withPlan(page, within, {
        plan: (inputs) => {
          const old = planFor(inputs);
          delete old.plannedPower.recruited;
          return old;
        },
      });
      await page.goto(base + url(within));
      await expect(page.getByText("24 participants who complete give 63% power, below the 80% target.")).toBeVisible();
      check((await page.getByText(/since this plan was calculated/).count()) === 0, "an older saved plan reads correctly and isn't called changed");
    })(),

    // 34 people don't fill every order of a schedule that repeats after 8.
    (async () => {
      const page = await open();
      await page.route(planPath(within), async (route) => {
        const response = await route.fetch();
        const doc = await response.json();
        doc.plans = [planFor({ ...INPUTS, measure_id: doc.protocol.measures.find((m) => typeof m === "object").id })];
        return route.fulfill({ response, json: { ...doc, cycle: 8 } });
      });
      await page.goto(base + url(within));
      await expect(page.getByText("With 40, every order has equally many people.")).toBeVisible();
      check(true, "a number that leaves the order of conditions unbalanced names the next that balances it");
    })(),

    // Each measure keeps the plan made for it. Calculating a second one used to replace the first.
    (async () => {
      const page = await open();
      await page.route(planPath(within), async (route) => {
        const response = await route.fetch();
        const doc = await response.json();
        const measure = doc.protocol.measures.find((m) => typeof m === "object");
        const [time, load] = [{ ...INPUTS, measure_id: measure.id }, { ...INPUTS, measure_id: "load", effect: 12, target_power: 0.9 }];
        doc.protocol.measures = [measure, { ...measure, id: "load", construct: "Reading speed" }, { ...measure, id: "lines", construct: "Pages opened" }];
        doc.plans = [planFor(time), { ...planFor(load), required: { ...planFor(load).required, recruitTotal: 52 } }];
        return route.fulfill({ response, json: doc });
      });
      await page.goto(base + url(within));
      const measure = page.getByRole("combobox", { name: "Measure" });
      const form = page.getByRole("form", { name: "Assumptions" });
      const choose = async (name) => {
        await measure.click();
        await page.getByRole("option", { name }).click();
      };
      await expect(page.getByText("Reading speed needs 52.")).toBeVisible();
      const first = await place(form);
      const places = [];
      await choose("Reading speed");
      await expect(page.getByRole("heading", { name: "Recruit 52 participants for reading speed" })).toBeVisible();
      await expect(page.getByRole("spinbutton", { name: "Effect to detect" })).toHaveValue("12");
      await expect(page.getByRole("spinbutton", { name: "Target power" })).toHaveValue("90");
      check((await page.getByText(/since this plan was calculated/).count()) === 0, "choosing another measure shows the plan made for it, with its own numbers");
      places.push(await place(form));
      await choose("Pages opened");
      await expect(page.getByRole("heading", { name: "No plan yet for pages opened" })).toBeVisible();
      await expect(page.getByRole("spinbutton", { name: "Effect to detect" })).toHaveValue("");
      places.push(await place(form));
      check(places.every((p) => p === first), `a measure without a plan says so, and the form stays where it is (${[first, ...places].join(", ")})`);
    })(),

    // A question with two answers is planned by the share who say yes, and calculated by the server.
    (async () => {
      const page = await open(url(await study("Plan fixture, yes or no", {
        apply: true,
        fields: { measures: [], measureIds: [], statements: ["Would you send it?"], statementAnswers: { points: 2 } },
      })));
      const form = page.getByRole("form", { name: "Assumptions" });
      const [first, second] = ["Without AI", "With Copilot"].map((name) => form.getByRole("spinbutton", { name }));
      await expect(form.getByText("Share of “Yes”.")).toHaveCount(2);
      check((await page.getByRole("spinbutton", { name: "Effect to detect" }).count()) === 0, "a yes or no question asks for two shares, not an effect and a spread");
      await first.fill("70");
      await second.fill("70");
      const before = await place(form);
      await page.getByRole("button", { name: "Calculate and save plan" }).click();
      await expect(form.getByText("Enter another share.")).toBeVisible();
      check((await place(form)) === before, "a refused share moves nothing");
      await second.fill("40");
      await page.getByRole("button", { name: "Calculate and save plan" }).click();
      await expect(page.getByRole("heading", { name: "Recruit 50 participants" })).toBeVisible();
      await expect(page.getByText(/below the 80% target\. Change this number or see what else helps\./)).toBeVisible();
      await page.getByRole("button", { name: "More…" }).click();
      await expect(page.getByRole("dialog").getByRole("spinbutton")).toHaveCount(1);
      check(true, "two shares give a number, and More has only what this test uses");
      await shot(page, "shares");
    })(),

    // The protocol's number moved on after the plan was saved.
    (async () => {
      const page = await open();
      await withPlan(page, within, { plan: (inputs) => ({ ...planFor(inputs, 40), stale: true }) });
      await page.goto(base + url(within));
      await expect(page.getByText("Out of date. Your protocol now plans to recruit 24, not 40. Calculate again to update it.")).toBeVisible();
      await expect(page.getByText(/63% power/)).toBeHidden();
      await page.getByRole("button", { name: "Calculate and save plan" }).click();
      await expect(page.getByText(/Your protocol plans to recruit 24, which gives 63% power/)).toBeVisible();
      check(true, "a plan is judged on the protocol's number now, never on an older one");
    })(),

    // An order effect the design can't balance: the simulation rejects without
    // any real difference, and nothing on the page may call that power.
    (async () => {
      const page = await open(url(await study("Plan fixture, order effect", { apply: true })));
      await page.getByRole("spinbutton", { name: "Effect to detect" }).fill("5");
      await page.getByRole("spinbutton", { name: "SD of differences" }).fill("10");
      await page.getByRole("button", { name: "More…" }).click();
      await page.getByRole("spinbutton", { name: "Order effect" }).fill("10");
      await page.getByRole("spinbutton", { name: "Simulation runs" }).fill("200");
      await page.getByRole("button", { name: "Done" }).click();
      await page.getByRole("button", { name: "Calculate and save plan" }).click();
      await expect(page.getByRole("heading", { name: "No sample size can be reported" })).toBeVisible({ timeout: 30_000 });
      await expect(page.getByText(/the test finds a difference in \d+% of studies where there is none\. It should be 5%\./)).toBeVisible();
      await expect(page.locator(".text-critical", { hasText: "Too many false positives" })).toBeVisible();
      await expect(page.getByText(/Not shown\. Under these assumptions the curve would count false positives/)).toBeVisible();
      const words = await page.getByRole("region", { name: "Plan" }).innerText();
      check(!/Enough|below the|meeting the/.test(words) && (await page.getByRole("img", { name: /^Power curve/ }).count()) === 0, "a withheld sample size is explained and never read as enough");
    })(),

    // Almost everybody drops out: the page says how few are left. It used to
    // read them as the planner's smallest size.
    (async () => {
      const page = await open(url(await study("Plan fixture, few left", { apply: true })));
      await page.getByRole("spinbutton", { name: "Effect to detect" }).fill("0.1");
      await page.getByRole("spinbutton", { name: "SD of differences" }).fill("10");
      await page.getByRole("spinbutton", { name: "Expected dropout" }).fill("90");
      await page.getByRole("button", { name: "More…" }).click();
      await page.getByRole("spinbutton", { name: "Simulation runs" }).fill("200");
      await page.getByRole("button", { name: "Done" }).click();
      await page.getByRole("button", { name: "Calculate and save plan" }).click();
      await expect(page.getByText("Your protocol plans to recruit 24, which gives 0% power, below the 80% target.")).toBeVisible({ timeout: 30_000 });
      await expect(page.getByRole("heading", { name: "No sample size up to 1,000 reaches the target" })).toBeVisible();
      check(true, "with almost nobody left, the plan says so, and says how far it looked");
    })(),

    // False positives by chance alone: there are no effects to change.
    (async () => {
      const page = await open();
      await withPlan(page, within, {
        plan: (inputs) => ({ ...planFor(inputs), required: null, requiredWithheld: { code: "inflated-null-rejection", message: "", nullRejection: { power: 0.07 } } }),
      });
      await page.goto(base + url(within));
      await expect(page.getByText(/In this simulation, the test finds a difference in 7% of studies.*Use more simulation runs/)).toBeVisible();
      check((await page.getByText(/Change those effects/).count()) === 0, "without a period or order effect, the page doesn't ask to change one");
    })(),

    // Three conditions are planned pair by pair.
    (async () => {
      const three = await study("Plan fixture, three conditions", { apply: true, fields: { conditions: ["No AI", "Chat", "Agent"], controlConditions: ["No AI"] } });
      const page = await open(url(three));
      await page.getByRole("spinbutton", { name: "Effect to detect" }).fill("0.5");
      await page.getByRole("spinbutton", { name: "SD of differences" }).fill("1");
      await page.getByRole("button", { name: "Calculate and save plan" }).click();
      await expect(page.getByRole("heading", { name: /^Recruit (48|54|60) participants/ })).toBeVisible();
      await expect(page.getByText("Enough for each of the 3 pairs of conditions.")).toBeVisible();
      check(true, "three conditions get a number that is enough for every pair");
    })(),
    (async () => {
      const one = await study("Plan fixture, one condition", { apply: true, fields: { design: "between-subjects", counterbalanced: false, conditions: ["With Copilot"], controlConditions: [] } });
      const page = await open(url(one));
      await expect(page.getByRole("heading", { name: "Nothing to compare" })).toBeVisible();
      check((await page.getByRole("button", { name: "Non-compliance sensitivity" }).count()) === 0, "with one condition, no tool that compares two groups is offered");
    })(),
    (async () => {
      const fields = { design: "between-subjects", counterbalanced: false, conditions: ["Everyone"], controlConditions: [], plannedParticipants: 40, measures: ["Time to first passing test", "workload"], measureIds: ["E1", "E12"], relate: true };
      const page = await open(url(await study("Plan fixture, relations", { apply: true, fields })));
      const relations = page.getByRole("region", { name: "Relations between measures" });
      await expect(relations).toContainText("With 40 participants, a relation of 0.44 or stronger is found");
      await expect(relations).toContainText("takes 90.");
      check((await page.getByText("Nothing to compare").count()) === 0, "a correlational study is told how strong a relation its participants can show");
    })(),
  ]);

  const page = await open();
  let body = null;
  await page.route(`${base}/studies/${between}/plan/noncompliance`, async (route) => {
    body = route.request().postDataJSON();
    await route.fulfill({
      json: {
        estimators: {
          itt: { bias: -0.08, coverage: 0.93, power: 0.7, refused: 0 },
          "exclude-detected": { bias: -0.03, coverage: 0.95, power: 0.72, refused: 0 },
          "as-detected": { bias: 0.11, coverage: 0.9, power: 0.8, refused: 0 },
        },
        requiredN: { itt: 52, "exclude-detected": 48 },
        detection: { sensitivity: body.sensitivity, specificity: body.specificity, source: "entered" },
      },
    });
  });
  await page.goto(base + url(between));
  const tool = page.getByRole("button", { name: "Non-compliance sensitivity" });
  await tool.click();
  const dialog = page.getByRole("dialog", { name: "Non-compliance sensitivity" });
  await expect(dialog).toBeVisible();
  /** Where the tool's frame and everything in its form stand. */
  const stand = async (step) => {
    const form = JSON.parse(await place(dialog.locator("form"))).y;
    const all = await dialog.locator("label, legend, input, [role=combobox], button[type=submit], h4").evaluateAll((parts) => parts.map((part) => Math.round(part.getBoundingClientRect().top)));
    return { step, at: JSON.stringify([await place(dialog), ...all.map((top) => top - Math.round(form))]) };
  };
  const stood = [await stand("open")];
  await dialog.getByRole("button", { name: "Run simulation" }).click();
  await expect(dialog.getByText("Enter a percentage from 0 to 100.")).toHaveCount(2);
  stood.push(await stand("refused"));
  await page.getByRole("spinbutton", { name: "Sensitivity" }).fill("85");
  await page.getByRole("spinbutton", { name: "Specificity" }).fill("97,5");
  await page.getByRole("spinbutton", { name: "Controls who use AI" }).fill("0.5");
  await page.getByRole("button", { name: "Run simulation" }).click();
  await expect(page.getByRole("table", { name: "Simulated estimates by analysis" })).toBeVisible();
  check(
    body?.sensitivity === 0.85 && body?.specificity === 0.975 && body?.control_violation === 0.005 && body?.n_per_arm === 12,
    `non-compliance rates are typed as percentages and sent as fractions (${JSON.stringify(body)})`,
  );
  await shot(page, "non-compliance");
  const answered = [await stand("answered")];
  await dialog.getByRole("combobox", { name: "Who they are" }).click();
  await page.getByRole("option", { name: /By skill/ }).click();
  await expect(dialog.getByText("The table doesn’t include your changes yet.")).toBeVisible();
  answered.push(await stand("changed"));
  await shot(page, "non-compliance-changed");
  const jumps = [stood, answered].flatMap((steps) => steps.filter(({ at }) => at !== steps[0].at).map(({ step }) => step));
  check(!jumps.length && JSON.parse(answered[0].at)[0] === JSON.parse(stood[0].at)[0], `nothing in the tool moves, whatever is typed, refused, answered or changed (${jumps.join(", ") || "still"})`);
}
