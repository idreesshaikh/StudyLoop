/* Settings: the researcher's own model, their Semantic Scholar key, the appearance.
 * The answers are made up here, so that no other screen's checks find a model connected;
 * middleware/tests/test_preferences.py checks the server's side. */
const EMPTY = {
  editable: true,
  assistant: { connected: false, model: "", baseUrl: "https://api.mistral.ai/v1", hasKey: false },
  papers: { hasKey: false, papers: 0, venuesRead: 0, updated: "", filling: true },
};

/** Serve these settings, and a provider that knows one key and one good model. */
async function mockSettings(page, start = EMPTY) {
  let now = structuredClone(start);
  const sent = [];
  await page.route("**/preferences**", async (route) => {
    const request = route.request();
    const what = `${request.method()} ${new URL(request.url()).pathname}`;
    const body = request.postDataJSON();
    if (request.method() !== "GET") sent.push([what, body]);
    const refuse = (detail) => route.fulfill({ status: 422, json: { detail } });
    if (what === "POST /preferences/models")
      return ["good-key", "", undefined].includes(body.key)
        ? route.fulfill({ json: { models: ["mistral-5-nano", "tiny-model"] } })
        : refuse("The provider doesn’t accept this key. Check that all of it was copied.");
    if (what === "PUT /preferences/assistant") {
      if (body.model === "tiny-model") return refuse("tiny-model misread a simple test message, so it would misread yours too. Choose a larger model.");
      now.assistant = { connected: true, model: body.model, baseUrl: body.baseUrl, hasKey: true };
    }
    if (what === "DELETE /preferences/assistant") now = structuredClone(EMPTY);
    if (what === "PUT /preferences/papers") now.papers.hasKey = Boolean(body.key);
    return route.fulfill({ json: now });
  });
  return sent;
}

export default async function settings({ base, study, open, place, check, expect, shot }) {
  const empty = await study("Settings fixture");

  await Promise.all([
    (async () => {
      const page = await open();
      const sent = await mockSettings(page);
      await page.goto(`${base}/studies/${empty}?tab=protocol`);
      await page.getByRole("link", { name: "Connect a model" }).click();
      await expect(page.getByRole("heading", { level: 1, name: "Settings" })).toBeFocused();
      const key = page.getByLabel("Key", { exact: true });
      const connect = page.getByRole("button", { name: "Connect", exact: true });
      const before = await place(connect);
      await connect.click();
      await expect(page.getByRole("alert")).toContainText("Paste the key");
      await expect(key).toBeFocused();
      check(sent.length === 0, "without a key nothing is sent, and the page says what is missing");
      await key.fill("wrong-key");
      await expect(page.getByRole("alert")).toContainText("doesn’t accept this key");
      await shot(page, "settings-refused");
      await key.fill("good-key");
      const models = page.getByRole("combobox", { name: "Model" });
      await expect(models).toContainText("mistral-5-nano");
      await expect(page.getByRole("alert")).toHaveCount(0);
      await models.click();
      await page.getByRole("option", { name: "tiny-model" }).click();
      await connect.click();
      await expect(page.getByRole("alert")).toContainText("Choose a larger model");
      check((await place(connect)) === before, "neither a refusal nor the list of models moves the Connect button");
      await models.click();
      await page.getByRole("option", { name: "mistral-5-nano" }).click();
      await connect.click();
      const back = page.getByRole("link", { name: "Back to the study" });
      await expect(back).toBeVisible();
      await expect(key).toHaveValue("");
      check(!(await page.content()).includes("good-key"), "a saved key is never shown again");
      await shot(page, "settings-connected");
      await back.click();
      await expect(page.getByRole("heading", { level: 1, name: "Settings fixture" })).toBeVisible();
      check(new URL(page.url()).searchParams.get("tab") === "protocol", "after connecting, one press leads back to the study");
    })(),

    (async () => {
      const page = await open();
      const sent = await mockSettings(page);
      await page.goto(`${base}/settings`);
      const provider = page.getByRole("combobox", { name: "Provider" });
      await provider.click();
      await page.getByRole("option", { name: "Ollama, on this computer" }).click();
      await expect(page.getByLabel("Key", { exact: true })).toHaveCount(0);
      await expect(page.getByRole("combobox", { name: "Model" })).toBeVisible();
      await provider.click();
      await page.getByRole("option", { name: "Another provider" }).click();
      await page.getByLabel("Address").fill("https://models.example.org/v1");
      await expect(page.getByLabel("Key", { exact: true })).toBeVisible();
      check(sent.every(([, body]) => body.baseUrl.startsWith("http://127.0.0.1:11434")), "a program on this computer needs no key, and another provider its address");
      await page.getByLabel("Semantic Scholar key").fill("papers-key");
      await page.getByRole("button", { name: "Save key" }).click();
      await page.getByRole("button", { name: "Remove key" }).click();
      await expect(page.getByRole("button", { name: "Save key" })).toBeVisible();
      check(true, "a Semantic Scholar key can be saved and removed");
    })(),

    (async () => {
      const page = await open();
      await mockSettings(page, { ...EMPTY, editable: false });
      await page.goto(`${base}/settings`);
      await expect(page.getByText("The person who runs this server sets this.")).toBeVisible();
      check(await page.getByRole("main").getByRole("textbox").count() === 0 && await page.getByLabel(/key/i).count() === 0, "on somebody else’s server there is nothing to fill in, and the page says who can");
    })(),

    (async () => {
      const page = await open();
      let fail = true;
      await mockSettings(page);
      await page.route("**/preferences", (route) => (fail ? route.fulfill({ status: 502, body: "Bad Gateway" }) : route.fallback()));
      await page.goto(`${base}/settings`);
      await expect(page.getByRole("alert")).toContainText("The settings couldn’t be loaded.");
      fail = false;
      await page.getByRole("button", { name: "Try again" }).click();
      await expect(page.getByRole("combobox", { name: "Provider" })).toBeVisible();
      check(true, "settings that fail to load can be tried again");
    })(),

    (async () => {
      const page = await open("/settings", { viewport: { width: 320, height: 568 } });
      await expect(page.getByRole("combobox", { name: "Provider" })).toBeVisible();
      check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "Settings fits a 320px phone");
    })(),
  ]);
}
