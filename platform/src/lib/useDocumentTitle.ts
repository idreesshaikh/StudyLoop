import { useEffect } from "react";
import { useLocation } from "react-router-dom";
import { documentTitle, SITE_NAME, type TitleInput } from "./documentTitle.ts";

/** Sets the document title for the current route. */
export function useRouteTitle(names: Pick<TitleInput, "studyName"> = {}) {
  const { pathname, search } = useLocation();
  const { studyName } = names;
  useEffect(() => {
    document.title = documentTitle({ pathname, search, studyName });
  }, [pathname, search, studyName]);
}

/** Names a screen its address doesn't: sign-in shown in place of another page,
 * or a study that can't be opened. Runs after the route's own title. */
export function useScreenTitle(name: string | null) {
  const { pathname, search } = useLocation();
  useEffect(() => {
    if (!name) return;
    const timer = setTimeout(() => { document.title = `${name} · ${SITE_NAME}`; });
    return () => clearTimeout(timer);
  }, [name, pathname, search]);
}
