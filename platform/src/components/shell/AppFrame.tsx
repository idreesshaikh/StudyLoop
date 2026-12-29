import { useEffect, useRef, useSyncExternalStore } from "react";
import { Link, NavLink, useLocation, useMatch } from "react-router-dom";
import { Settings } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Announcer } from "@/components/shell/Announcer";
import { GuideLink } from "@/components/shell/GuideLink";
import { Wordmark } from "@/components/brand/Wordmark";
import { useAuth } from "@/lib/auth.tsx";
import { cn } from "@/lib/cn";
import { GUIDE } from "@/lib/guide";
import { signInHref } from "@/lib/returnTo";
import { useRouteTitle } from "@/lib/useDocumentTitle";
import { browserNameStore, studyDisplayName, studyNamesVersion, subscribeStudyNames } from "@/lib/studyNames";

const DESTINATIONS = [
  { to: "/home", label: "Studies" },
  { to: "/repertoire", label: "Templates" },
];

/* One bar, the same height and column on every page. A study brings its own
 * (StudyHome), with its name and sections where this one has the product's. */
export function AppFrame({ children }: { children: React.ReactNode }) {
  const { hasCredential } = useAuth();
  // No-auth mode already reports a credential.
  const signedOut = !hasCredential;
  const { pathname, search } = useLocation();
  const studyId = useMatch("/studies/:id")?.params.id;
  /* Re-read the study's name once its summary has remembered it. */
  useSyncExternalStore(subscribeStudyNames, studyNamesVersion, studyNamesVersion);
  useRouteTitle({
    studyName: studyId
      ? studyDisplayName(browserNameStore(), studyId)
      : undefined,
  });

  /* A new page takes the focus the old page's link had, so a keyboard or screen
   * reader starts at the page's name instead of at nothing. Pages that load
   * first show their name later, so wait for it. */
  const firstPath = useRef(pathname);
  useEffect(() => {
    if (firstPath.current === pathname) return;
    firstPath.current = "";
    const deadline = performance.now() + 3000;
    let frame = 0;
    const settle = () => {
      if (document.activeElement && document.activeElement !== document.body) return;
      const heading = document.querySelector<HTMLElement>("main h1");
      if (heading) {
        heading.tabIndex = -1;
        heading.focus({ preventScroll: true });
      } else if (performance.now() < deadline) frame = requestAnimationFrame(settle);
    };
    frame = requestAnimationFrame(settle);
    return () => cancelAnimationFrame(frame);
  }, [pathname]);

  return (
    <div className="relative flex h-dvh min-h-0 flex-col overflow-hidden">
      <a href="#workspace-content" className="sr-only rounded-control bg-surface-raised type-control text-accent shadow-lifted focus:not-sr-only focus:fixed focus:left-3 focus:top-3 focus:z-50 focus:p-3">
        Skip to main content
      </a>

      {import.meta.env.MODE === "demo" && (
        <p className="border-b border-border px-4 py-2 text-center type-caption text-muted">
          This is a demo with simulated participants, and it saves nothing.{" "}
          <a className="link" href={`${GUIDE}get-started/`}>Install StudyLoop</a>
        </p>
      )}

      {!studyId && (
        <header className="bar">
          <div className="bar-row">
            {/* Signed out, "home" is the public front, not the studies list the visitor cannot see. */}
            <Wordmark to={signedOut ? "/" : "/home"} />
            {!signedOut && (
              <nav aria-label="Main" className="bar-tabs">
                {DESTINATIONS.map(({ to, label }) => (
                  <NavLink key={to} to={to} end className="bar-tab type-control" data-label={label}>{label}</NavLink>
                ))}
              </nav>
            )}
            <div className="bar-actions">
              <GuideLink page={pathname === "/repertoire" ? "platform/templates/" : ""} />
              {signedOut ? (
                /* A visitor on a public page has one thing to do with an identity: acquire one. */
                <Button asChild variant="secondary" size="sm">
                  <Link to={signInHref(pathname + search)}>Sign in</Link>
                </Button>
              ) : (
                <NavLink to="/settings" className="toolbar-control touch-link" aria-label="Settings" title="Settings">
                  <Settings aria-hidden />
                </NavLink>
              )}
            </div>
          </div>
        </header>
      )}

      {/* A study's own bar sits inside main, so its skip target is the
        * section below that bar (StudyHome). */}
      <main
        id={studyId ? undefined : "workspace-content"}
        tabIndex={studyId ? undefined : -1}
        className={cn("relative min-h-0 min-w-0 flex-1 outline-none", studyId ? "overflow-hidden short:overflow-auto" : "overflow-auto")}
      >
        {children}
      </main>
      <Announcer />
    </div>
  );
}
