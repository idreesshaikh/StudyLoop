/* Literature: adding papers, reading them, protocol links and related work.
 * Papers and their relations are served from fixtures, so the checks never depend on
 * a citation service; the protocol is a real applied study. */

const paper = (n, extra = {}) => ({
  paperRef: `doi:10.1234/p${n}`,
  title: `Paper ${n}: assistance and debugging`,
  authors: [`Alex Author${n}`, "Sam Second"],
  year: 2000 + n,
  venue: "",
  abstract: `Synthetic abstract ${n}.`,
  doi: `10.1234/p${n}`,
  arxivId: "",
  url: "",
  citationCount: n,
  hasFullText: false,
  links: [],
  addedAt: `2026-01-${String(n).padStart(2, "0")}T00:00:00Z`,
  ...extra,
});

const node = (ref, title, ingested, year = 2020) => ({ paperRef: ref, title, authors: [`${title.split(" ")[0]} Writer`], year, abstract: "", citationCount: 3, ingested });

/** Three study papers and twelve related ones: Paper 1 and Paper 3 cite four
 * each, four cite Paper 2, Paper 1 cites Paper 2. Nothing similar. */
function graphFor(studyId) {
  const nodes = [1, 2, 3].map((n) => node(`doi:10.1234/p${n}`, `Paper ${n}: assistance and debugging`, true, 2000 + n));
  const edges = [{ src: "doi:10.1234/p1", dst: "doi:10.1234/p2", kind: "references" }];
  for (let i = 1; i <= 12; i++) {
    const ref = `doi:10.1234/r${i}`;
    nodes.push(node(ref, `Related ${i} on code review`, false, 2010 + i));
    const anchor = i <= 4 ? 1 : i <= 8 ? 2 : 3;
    edges.push({ src: `doi:10.1234/p${anchor}`, dst: ref, kind: anchor === 2 ? "citations" : "references" });
  }
  return { studyId, nodes, edges };
}

/** Serve `papers` and their relations for one study; record what the page sends. */
async function serve(page, studyId, papers, { graph = graphFor(studyId), deleteStatus = 200 } = {}) {
  const sent = { posts: [], puts: [], deletes: [] };
  await page.route(`**/studies/${studyId}/papers**`, async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (request.resourceType() === "document") return route.continue();
    if (path.endsWith("/papers/graph")) return route.fulfill({ json: graph });
    if (path.endsWith("/papers") && request.method() === "GET") return route.fulfill({ json: papers });
    if (path.endsWith("/papers") && request.method() === "POST") {
      const body = request.postDataJSON();
      sent.posts.push(body);
      const added = paper(9, { paperRef: `doi:${body.doi}`, doi: body.doi, title: "Paper 9: newly added", addedAt: "2026-02-01T00:00:00Z" });
      papers.push(added);
      return route.fulfill({ json: { paperRef: added.paperRef, title: added.title } });
    }
    if (path.endsWith("/links") && request.method() === "PUT") {
      const { targets } = request.postDataJSON();
      sent.puts.push(targets);
      return route.fulfill({ json: { paperRef: decodeURIComponent(path.split("/papers/")[1].replace(/\/links$/, "")), links: [...new Set(targets)].sort() } });
    }
    if (request.method() === "DELETE") {
      sent.deletes.push(path);
      return deleteStatus === 200
        ? route.fulfill({ json: { deleted: path } })
        : route.fulfill({ status: deleteStatus, json: { detail: "The service is restarting. Try again in a moment." } });
    }
    return route.continue();
  });
  return sent;
}

const focused = (page) => page.evaluate(() => {
  const el = document.activeElement;
  return el ? { tag: el.tagName, name: el.getAttribute("aria-label") ?? el.textContent?.trim().slice(0, 80) ?? "", id: el.id } : null;
});

export default async function library({ base, study, open, check, expect }) {
  const plain = await study("Literature fixture without a protocol");
  const applied = await study("Literature fixture with a protocol", { apply: true });
  const tab = (id) => `${base}/studies/${id}?tab=literature`;

  await Promise.all([
    /* Adding: pasted links, repeats, refusals. */
    (async () => {
      const page = await open();
      const papers = [paper(1), paper(2)];
      const sent = await serve(page, plain, papers);
      await page.goto(tab(plain));
      const field = page.getByRole("textbox", { name: "Search words, link, DOI or arXiv ID" });
      const rows = page.getByRole("list", { name: "Study papers" });
      await expect(rows.getByRole("button", { name: /Paper 1:/ })).toBeVisible();
      check(!/Never refreshed|candidates/.test(await page.locator("main").innerText()), "the Literature tab has no corpus freshness line");

      await field.fill("https://dl.acm.org/doi/10.1234/p9.");
      await field.press("Enter");
      await expect(rows.getByRole("button", { name: /Paper 9:/ })).toHaveAttribute("aria-current", "true");
      check(sent.posts.length === 1 && sent.posts[0].doi === "10.1234/p9", "a publisher link is looked up by the DOI inside it, without the trailing full stop");
      await expect(page.getByText("Added “Paper 9: newly added”.")).toBeVisible();
      check((await focused(page))?.tag === "INPUT" && (await field.inputValue()) === "", "after adding, the field is empty and keeps the focus for the next paper");

      await field.fill("doi:10.1234/p1,");
      await field.press("Enter");
      await expect(page.getByText("“Paper 1: assistance and debugging” is already in this study.")).toBeVisible();
      await expect(rows.getByRole("button", { name: /Paper 1:/ })).toHaveAttribute("aria-current", "true");
      check(sent.posts.length === 1, "a paper that is already there is selected and named, not added again");

      await field.fill("https://ieeexplore.ieee.org/document/9402020");
      await field.press("Enter");
      await expect(field).toHaveAttribute("aria-invalid", "true");
      await expect(field).toHaveAccessibleDescription(/ieeexplore\.ieee\.org/);
      check((await focused(page))?.tag === "INPUT", "a link without a DOI is explained beside the field, which keeps the focus");
      await field.fill("https://ieeexplore.ieee.org/document/9402020x");
      await expect(field).not.toHaveAttribute("aria-invalid", "true");
      check(true, "the error clears once the field changes");
    })(),

    /* Words search the library of published studies, from an empty page too. */
    (async () => {
      const page = await open();
      const papers = [];
      await serve(page, plain, papers, { graph: { studyId: plain, nodes: [], edges: [] } });
      const found = [1, 2, 3].map((n) => ({ ref: `doi:10.1234/f${n}`, title: `Found ${n} on maps`, authors: ["Mia Maps"], year: 2020 + n, venue: "CHI", abstract: "Synthetic abstract.", citationCount: 4, people: n === 1 ? "24 participants" : "", design: n === 1 ? "within" : "", inStudy: false }));
      const asked = [];
      await page.route(`**/studies/${plain}/papers/found?**`, (route) => {
        const words = new URL(route.request().url()).searchParams.get("q");
        asked.push(words);
        return route.fulfill({ json: { library: 33_000, papers: words.includes("map") ? found : [] } });
      });
      await page.route(`**/studies/${plain}/papers/from-graph`, async (route) => {
        const { ref } = route.request().postDataJSON();
        papers.push(paper(1, { paperRef: ref, title: "Found 1 on maps" }));
        await route.fulfill({ json: { studyId: plain, paperRef: ref, title: "Found 1 on maps", edgesPending: false } });
      });
      await page.goto(tab(plain));
      const field = page.getByRole("textbox", { name: "Search words, link, DOI or arXiv ID" });
      const go = page.locator("form button[type=submit]");
      const spot = JSON.stringify(await go.boundingBox());
      await field.fill("10.1234/p9");
      await expect(go).toHaveText(/^Add paper/);
      await field.fill("no such thing");
      await expect(go).toHaveText(/^Search/);
      check(JSON.stringify(await go.boundingBox()) === spot, "the button says whether it searches or adds, and stays as it is");
      await field.press("Enter");
      await expect(page.getByText("No published study found. Try other words, or paste a link.")).toBeVisible();
      await expect(page.getByRole("heading", { name: "No papers yet" })).toBeVisible();
      await field.fill("map or list");
      await field.press("Enter");
      const rows = page.getByRole("list", { name: "Found papers" }).getByRole("button");
      await expect(rows).toHaveCount(3);
      await expect(rows.first()).toContainText(/24 participants, within-subjects/);
      const details = page.getByRole("region", { name: "Paper details" });
      await expect(details).toContainText("24 participants, within-subjects");
      await expect(page.getByText("3 papers from Semantic Scholar")).toBeVisible();
      const top = JSON.stringify(await rows.first().boundingBox());
      await details.getByRole("button", { name: "Add to study" }).click();
      await expect(rows.first()).toContainText("In this study");
      await expect(details.getByRole("button", { name: "Remove paper" })).toBeVisible();
      check(asked.join() === "no such thing,map or list" && JSON.stringify(await rows.first().boundingBox()).slice(0, 30) === top.slice(0, 30), "words find published studies with who took part in them, and one joins the study while the list stays");
      await page.getByRole("button", { name: "Close the search" }).click();
      await expect(page.getByRole("radio", { name: "In study (1)" })).toBeChecked();
      const list = page.getByRole("list", { name: "Study papers" }).getByRole("button");
      await expect(list).toHaveCount(1);
      check(JSON.stringify(await list.first().boundingBox()).slice(0, 30) === top.slice(0, 30), "closing the search leaves the study’s papers where the found ones were");
    })(),

    /* Protocol links by their text; stored links that the protocol lacks are kept. */
    (async () => {
      const page = await open();
      const sent = await serve(page, applied, [paper(1, { links: ["RQ-1", "RQ-99"] }), paper(2)]);
      await page.goto(tab(applied));
      await page.getByRole("list", { name: "Study papers" }).getByRole("button", { name: /Paper 1:/ }).click();
      const links = page.getByRole("region", { name: "Protocol links" });
      const question = links.getByRole("checkbox", { name: "Does access to an AI assistant change debugging time?" });
      await expect(question).toBeChecked();
      const old = links.getByRole("group", { name: "No longer in the protocol" }).getByRole("checkbox", { name: "RQ-99" });
      await expect(old).toBeChecked();
      await links.getByRole("checkbox", { name: "With Copilot" }).check();
      await links.getByRole("checkbox", { name: "Without AI" }).check();
      await expect.poll(() => sent.puts.length).toBe(2);
      check(JSON.stringify([...sent.puts[1]].sort()) === JSON.stringify(["RQ-1", "RQ-99", "With Copilot", "Without AI"]), "each tick is saved at once, and a link the protocol no longer names is kept");
      await old.uncheck();
      await expect.poll(() => sent.puts.length).toBe(3);
      await expect(old).not.toBeChecked();
      const rows = page.getByRole("list", { name: "Study papers" });
      await rows.getByRole("button", { name: /Paper 2:/ }).click();
      await rows.getByRole("button", { name: /Paper 1:.*3 protocol links/ }).click();
      await expect(links.getByRole("checkbox", { name: "Without AI" })).toBeChecked();
      check(true, "the links are still there after reading another paper");
      await page.route(`**/studies/${applied}/papers/*/links`, (route) => route.fulfill({ status: 503, json: { detail: "The service is restarting. Try again in a moment." } }));
      // Not uncheck(): the failed save can tick it again before that looks.
      await question.click();
      await expect(links.getByRole("alert")).toContainText("Try again");
      await expect(question).toBeChecked();
      check(true, "a link that can't be saved says so beside its heading, and shows what is stored");

      const other = await open();
      await serve(other, plain, [paper(1, { links: ["RQ-7"] }), paper(2)]);
      await other.goto(tab(plain));
      await other.getByRole("list", { name: "Study papers" }).getByRole("button", { name: /Paper 2:/ }).click();
      await expect(other.getByRole("heading", { name: /Paper 2:/ })).toBeVisible();
      check(await other.getByText("Protocol links", { exact: true }).count() === 0, "without a protocol there is nothing to link to, and no links field");
    })(),

    /* What the protocol cites is offered until the study holds it. */
    (async () => {
      const page = await open();
      const papers = [];
      await serve(page, applied, papers, { graph: { studyId: applied, nodes: [], edges: [] } });
      const refs = ["doi:10.1234/P1", "doi:10.1234/p2"];
      await page.route(`**/studies/${applied}/protocol`, async (route) => {
        const response = await route.fetch();
        const body = await response.json();
        body.document.literature = refs.map((paperRef) => ({ paperRef, justifies: ["RQ-1"] }));
        await route.fulfill({ response, json: body });
      });
      let down = true;
      await page.route(`**/studies/${applied}/papers/from-graph`, (route) => {
        const { ref } = route.request().postDataJSON();
        if (down && papers.length) return route.fulfill({ status: 502, json: { detail: "Semantic Scholar didn’t answer." } });
        const added = paper(ref.endsWith("1") ? 1 : 2);
        papers.push(added);
        return route.fulfill({ json: { studyId: applied, paperRef: added.paperRef, title: added.title, edgesPending: false } });
      });
      await page.goto(tab(applied));
      await expect(page.getByText("The protocol cites 2 papers that aren’t here.")).toBeVisible();
      await page.getByRole("button", { name: "Add them" }).click();
      const rows = page.getByRole("list", { name: "Study papers" }).getByRole("button");
      await expect(rows).toHaveCount(1);
      await expect(page.getByRole("button", { name: "Try again" })).toBeVisible();
      check(true, "papers the protocol cites but the study lacks are counted, and one that can’t be added says so");
      down = false;
      await page.getByRole("button", { name: "Try again" }).click();
      await expect(rows).toHaveCount(2);
      await expect(page.getByText("Added “Paper 1: assistance and debugging”.")).toBeVisible();
      await page.reload();
      await expect(rows).toHaveCount(2);
      check(await page.getByText(/The protocol cites/).count() === 0, "once they are here, nothing is said, whichever way the identifier is written");
    })(),

    /* Related papers: grouped by relation, read beside the list, added from there. */
    (async () => {
      const page = await open();
      const papers = [paper(1), paper(2), paper(3)];
      const graph = graphFor(plain);
      graph.edges.push({ src: "doi:10.1234/p2", dst: "doi:10.1234/r1", kind: "recommendations" });
      await serve(page, plain, papers, { graph });
      await page.route(`**/studies/${plain}/papers/from-graph`, async (route) => {
        const { ref } = route.request().postDataJSON();
        const added = graph.nodes.find((entry) => entry.paperRef === ref);
        added.ingested = true;
        papers.push(paper(20, { paperRef: ref, title: added.title }));
        await route.fulfill({ json: { studyId: plain, paperRef: ref, title: added.title, edgesPending: false } });
      });
      await page.goto(tab(plain));
      await page.getByRole("radio", { name: "Related (12)" }).click();
      const cited = page.getByRole("list", { name: "Cited by your papers (8)" }).getByRole("button");
      await expect(page.getByRole("list", { name: "Citing your papers (4)" })).toBeVisible();
      await expect(cited.first()).toContainText(/Related 1 on code review.*Connected to 2 of your papers/);
      check(true, "related papers are grouped by how they relate, the best connected first");
      const details = page.getByRole("region", { name: "Paper details" });
      await expect(cited.first()).toHaveAttribute("aria-current", "true");
      await expect(details.getByRole("heading", { name: "Related 1 on code review" })).toBeVisible();
      await page.getByRole("radio", { name: "In study (3)" }).click();
      await expect(page.getByRole("list", { name: "Study papers" }).getByRole("button").first()).toHaveAttribute("aria-current", "true");
      await expect(details.getByRole("heading", { name: /^Paper 3:/ })).toBeVisible();
      await page.getByRole("radio", { name: "Related (12)" }).click();
      check(true, "either list opens its first paper, so what is open is what is selected");
      await cited.first().click();
      await expect(details.getByRole("heading", { name: "Related 1 on code review" })).toBeVisible();
      await expect(details.getByText("Cited by Writer (2001)")).toBeVisible();
      await expect(details.getByText("Similar to Writer (2002)")).toBeVisible();
      await expect(cited.first()).toBeFocused();
      await page.keyboard.press("ArrowDown");
      await expect(details.getByRole("heading", { name: "Related 10 on code review" })).toBeVisible();
      check(true, "a related paper says which of the study's papers it is connected to, and the arrow keys go on to the next");
      await details.getByRole("button", { name: "Add to study" }).click();
      await expect(page.getByRole("radio", { name: "In study (4)" })).toBeVisible();
      await expect(page.getByRole("radio", { name: "Related (11)" })).toBeChecked();
      await expect(details.getByRole("heading", { name: "Related 10 on code review" })).toBeVisible();
      await expect(details.getByRole("button", { name: "Remove paper" })).toBeVisible();
      check(true, "a related paper joins the study and stays open, and the list goes on with what is left");

      const alone = await open();
      await serve(alone, plain, [paper(1)], { graph: { studyId: plain, nodes: [node("doi:10.1234/p1", "Paper 1", true)], edges: [] } });
      await alone.goto(tab(plain));
      await expect(alone.getByRole("searchbox")).toHaveCount(0);
      await alone.getByRole("radio", { name: "Related (0)" }).click();
      await expect(alone.getByText("No related papers found.")).toBeVisible();
      check(true, "a paper without related work says so, and a short list has no search");
    })(),

    /* Searching a longer list, and moving through it. */
    (async () => {
      const page = await open();
      await serve(page, plain, Array.from({ length: 14 }, (_, i) => paper(i + 1)));
      await page.goto(tab(plain));
      const rows = page.getByRole("list", { name: "Study papers" }).getByRole("button");
      await expect(rows).toHaveCount(14);
      await expect(page.getByRole("heading", { name: /Paper 14:/ })).toBeVisible();
      const top = () => rows.first().evaluate((row) => row.getBoundingClientRect().top);
      const before = await top();
      await rows.nth(3).click();
      check(await top() === before && (await rows.evaluateAll((all) => all.filter((row) => row.tabIndex === 0).length)) === 1, "the newest paper is open at first, choosing another moves nothing, and Tab passes the list in one step");
      const search = page.getByRole("searchbox", { name: "Search papers" });
      await search.fill("author1 paper 1");
      await expect(rows).toHaveCount(6);
      await expect(page.getByTestId("announcer")).toHaveText("6 matching papers");
      await search.fill("nothing like this");
      await expect(page.getByText("No paper matches.")).toBeVisible();
      await expect(page.getByRole("heading", { name: /Paper 11:/ })).toBeVisible();
      check(true, "a search says how it went, and never closes the open paper");
    })(),

    /* Removal that fails says so in its dialog and keeps the focus there. */
    (async () => {
      const page = await open();
      const sent = await serve(page, plain, [paper(1), paper(2)], { deleteStatus: 503 });
      await page.goto(tab(plain));
      await page.getByRole("list", { name: "Study papers" }).getByRole("button", { name: /Paper 2:/ }).click();
      await page.getByRole("button", { name: "Remove paper" }).click();
      const dialog = page.getByRole("dialog", { name: "Remove this paper?" });
      await expect(dialog.getByRole("button", { name: "Cancel" })).toBeFocused();
      await dialog.getByRole("button", { name: "Remove from study" }).click();
      await expect(dialog.getByRole("alert")).toContainText("Try again");
      check(sent.deletes.length === 1 && (await page.evaluate(() => document.activeElement?.closest("[role=dialog]") !== null)), "a failed removal is explained in its dialog, which keeps the focus");
    })(),

    /* On a phone the list and the paper are two steps with a way back. */
    (async () => {
      const page = await open(undefined, { viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });
      await serve(page, plain, [paper(1), paper(2), paper(3)]);
      await page.goto(tab(plain));
      const rows = page.getByRole("list", { name: "Study papers" });
      await rows.getByRole("button", { name: /Paper 2:/ }).click();
      await expect(page.getByRole("heading", { name: /Paper 2:/ })).toBeFocused();
      await expect(rows).toBeHidden();
      const back = page.getByRole("button", { name: "Papers", exact: true });
      await back.click();
      await expect(rows.getByRole("button", { name: /Paper 2:/ })).toBeFocused();
      const { root, view } = await page.evaluate(() => ({ root: document.documentElement.scrollWidth, view: innerWidth }));
      check(root <= view, "on a phone the paper replaces the list, and Papers returns to the same row without sideways scrolling");
    })(),
  ]);
}
