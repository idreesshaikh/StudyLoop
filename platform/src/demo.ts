/* The demo on the website: the example study, answered from the files that
 * scripts/build-demo.mjs saved. No other build contains this. */
const NOT_HERE = "This demo can’t do that. Install StudyLoop to try it with your own study.";
const ROOT = import.meta.env.BASE_URL;

export function startDemo() {
  if (location.pathname === ROOT) history.replaceState(null, "", `${ROOT}studies/${import.meta.env.VITE_DEMO_STUDY}/`);
  const fetchFile = window.fetch.bind(window);
  const saved: Promise<Record<string, { file: string; status: number; headers: Record<string, string> }>> =
    fetchFile(`${ROOT}answers/index.json`).then((answer) => answer.json());
  window.fetch = async (input, init) => {
    const { pathname, search } = new URL(input instanceof Request ? input.url : input, location.href);
    const asked = `${init?.method ?? "GET"} ${pathname}${search}`;
    const answer = (await saved)[asked];
    if (!answer) {
      console.warn(`Not in the demo: ${asked}`);
      return Response.json({ detail: NOT_HERE }, { status: 403 });
    }
    const file = await fetchFile(`${ROOT}answers/${answer.file}`, { signal: init?.signal });
    return new Response(await file.blob(), { status: answer.status, headers: answer.headers });
  };
}
