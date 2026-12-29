import { lazy, Suspense, useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { ChevronLeft } from "lucide-react";
import { ConversationView } from "@/components/conversation/ConversationView";
import { ExportStudy } from "@/components/shell/ExportStudy";
import { GuideLink } from "@/components/shell/GuideLink";
import { PageMessage } from "@/components/shell/PageMessage";
import { Button } from "@/components/ui/button";
import { Loading } from "@/components/ui/notice";
import { api } from "@/lib/api";
import { useAsync } from "@/lib/useAsync";
import { useScreenTitle } from "@/lib/useDocumentTitle";
import { browserNameStore, rememberStudyName, studyDisplayName } from "@/lib/studyNames";
import { STUDY_TABS, resolveStudyTab, type StudyTab as Tab } from "@/lib/studyTabs";

const loadLibrary = () => import("@/components/library/LibraryTab");
const loadData = () => import("@/components/charts/DataTab");
const loadPlan = () => import("@/components/charts/PowerPanel");
const loadRun = () => import("@/components/enrollment/EnrollmentPanel");
const LibraryTab = lazy(() => loadLibrary().then((module) => ({ default: module.LibraryTab })));
const DataTab = lazy(() => loadData().then((module) => ({ default: module.DataTab })));
const PowerPanel = lazy(() => loadPlan().then((module) => ({ default: module.PowerPanel })));
const EnrollmentPanel = lazy(() => loadRun().then((module) => ({ default: module.EnrollmentPanel })));
/* The first section comes up on its own; the others load behind it, so
 * switching never waits for code. A failure is retried by opening the section. */
const loadSections = () => [loadLibrary, loadPlan, loadRun, loadData].forEach((load) => void load().catch(() => undefined));

const SECTIONS = Object.keys(STUDY_TABS) as Tab[];
/** Where the guide explains each section. */
const GUIDE: Record<Tab, string> = {
  protocol: "platform/",
  literature: "platform/library/",
  plan: "platform/planning/",
  run: "platform/sessions/",
  data: "platform/data/",
};

export function StudyHome() {
  const { id = "" } = useParams();
  // Store the active tab in the URL for refresh and shared links.
  const [searchParams, setSearchParams] = useSearchParams();
  const tabParam = searchParams.get("tab");
  const tab: Tab = resolveStudyTab(tabParam);
  /* A section stays mounted once opened, so switching away never throws away
   * half-typed work. `active` tells it when it is on screen. */
  const [opened, setOpened] = useState<{ id: string; tabs: Tab[] }>({ id, tabs: [tab] });
  if (opened.id !== id) setOpened({ id, tabs: [tab] });
  else if (!opened.tabs.includes(tab)) setOpened({ id, tabs: [...opened.tabs, tab] });
  const visited = new Set(opened.tabs);
  const setTab = (next: Tab) => {
    /* The address is already on the last choice while its section is still
     * loading; `tab` is what is on screen until then. */
    if (next === resolveStudyTab(new URLSearchParams(window.location.search).get("tab"))) return;
    setSearchParams((prev) => {
      const params = new URLSearchParams(prev);
      params.set("tab", next);
      return params;
    });
  };
  const { data: study, error: studyError, missing, reload: reloadStudy } = useAsync(
    () => api.studySummary(id),
    [id],
  );
  const currentStudy = study?.id === id ? study : null;
  const hasProtocol = currentStudy?.hasProtocol ?? false;
  const studyName = studyDisplayName(browserNameStore(), id, currentStudy?.name);
  const serverName = currentStudy?.name;
  useEffect(() => {
    if (serverName) rememberStudyName(browserNameStore(), id, serverName);
  }, [id, serverName]);

  const loaded = Boolean(currentStudy);
  useEffect(() => {
    if (!loaded) return;
    const timer = window.setTimeout(loadSections, 300);
    return () => window.clearTimeout(timer);
  }, [loaded]);

  const problem = missing ? "Study not found" : "This study couldn’t be loaded";
  useScreenTitle(studyError && !currentStudy ? problem : null);

  if (studyError && !currentStudy) {
    return (
      <div id="workspace-content" tabIndex={-1} className="h-full overflow-auto outline-none">
        <PageMessage
          title={problem}
          line={studyError}
          action={missing ? <Button asChild><Link to="/home">Go to Studies</Link></Button> : <Button onClick={reloadStudy}>Try again</Button>}
        />
      </div>
    );
  }
  if (!currentStudy) {
    return (
      <div id="workspace-content" tabIndex={-1} className="mx-auto flex max-w-work flex-col gap-section p-gutter outline-none">
        {/* The page keeps one heading while it loads; the name is only shown
         * once the server confirms the study exists. */}
        <h1 className="sr-only">Study</h1>
        <Loading>Loading study…</Loading>
      </div>
    );
  }

  return (
    <div className="flex h-full flex-col short:h-auto">
      {/* One bar: the study's name, its sections, and the export. */}
      <header className="bar">
        <div className="bar-row bar-row--study">
          <div className="bar-name">
            <Link to="/home" aria-label="Back to studies" title="Studies" className="toolbar-control touch-link -ml-2.5">
              <ChevronLeft aria-hidden />
            </Link>
            <h1 dir="auto" className="bar-title type-control text-text" title={studyName}>
              {studyName}
            </h1>
          </div>

          <nav className="bar-tabs" aria-label="Study sections">
            {SECTIONS.map((section) => (
              <button
                type="button"
                key={section}
                onClick={() => setTab(section)}
                aria-current={tab === section ? "page" : undefined}
                data-label={STUDY_TABS[section]}
                className="bar-tab type-control"
              >
                {STUDY_TABS[section]}
              </button>
            ))}
          </nav>

          <div className="bar-actions">
            <GuideLink page={GUIDE[tab]} />
            <ExportStudy studyId={id} hasProtocol={hasProtocol} />
          </div>
        </div>

      </header>

      {/* This row clips; each section owns its one scroller. */}
      <div id="workspace-content" tabIndex={-1} className="flex min-h-0 flex-1 overflow-hidden outline-none short:overflow-visible">
        <Suspense fallback={<Loading className="p-gutter">Loading section…</Loading>}>
          {SECTIONS.map((section) => {
            const active = section === tab;
            if (!active && !visited.has(section)) return null;
            /* min-w-0: a definite width lets long content wrap instead of
             * pushing the column off the side of a phone. */
            return (
              <div key={section} hidden={!active} className="min-h-0 min-w-0 flex-1">
                {section === "protocol" && (
                  <ConversationView
                    key={id}
                    studyId={id}
                    summary={currentStudy}
                    onProtocolChanged={reloadStudy}
                  />
                )}
                {section === "literature" && <LibraryTab key={id} studyId={id} active={active} hasProtocol={hasProtocol} />}
                {section === "plan" && <PowerPanel key={id} studyId={id} active={active} hasProtocol={hasProtocol} />}
                {section === "run" && <EnrollmentPanel key={id} studyId={id} active={active} hasProtocol={hasProtocol} />}
                {section === "data" && <DataTab key={id} studyId={id} active={active} hasProtocol={hasProtocol} />}
              </div>
            );
          })}
        </Suspense>
      </div>
    </div>
  );
}
