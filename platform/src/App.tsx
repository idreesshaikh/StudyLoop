import { lazy, Suspense } from "react";
import { Navigate, Outlet, Route, Routes, Link, useLocation } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { AppFrame } from "@/components/shell/AppFrame";
import { PageErrorBoundary } from "@/components/shell/PageErrorBoundary";
import { PageMessage } from "@/components/shell/PageMessage";
import { SignInScreen } from "@/components/shell/SignInScreen";
import { useAuth } from "@/lib/auth.tsx";

/* Route-level code splitting. The template collection and study workspace (the
 * two heaviest subtrees  -  the workspace pulls the whole conversation, charts,
 * constellation, and enrollment stack) load only when the researcher actually
 * opens them, instead of riding in the first payload everyone pays for. The
 * chrome (AppFrame + auth) stays eager: it is on every signed-in screen and
 * must paint immediately. */

const Studies = lazy(() =>
  import("@/pages/Studies").then((m) => ({ default: m.Studies })),
);
const StudyHome = lazy(() =>
  import("@/pages/StudyHome").then((m) => ({ default: m.StudyHome })),
);
const Settings = lazy(() =>
  import("@/pages/Settings").then((m) => ({ default: m.Settings })),
);
const Templates = lazy(() =>
  import("@/pages/Templates").then((m) => ({ default: m.Templates })),
);

/* A route's fallback while its chunk loads. Chunks are small, so this rarely
 * lasts a frame: nothing is drawn, rather than a third loading look. */
function PageFallback() {
  return null;
}

/* Templates are publicly readable; creating a study still requires an identity. */
const PUBLIC_PATHS = new Set(["/repertoire"]);

function Shell() {
  const { config, hasCredential, resolving } = useAuth();
  const { pathname } = useLocation();
  // While the server's sign-in mode is still being fetched, show
  // neither the app nor the sign-in card  -  `hasCredential` reads false for
  // that whole window even for an already-signed-in session, and rendering
  // the sign-in screen on its say-so flashes it on every refresh.
  if (resolving) return null;
  if (
    config.mode !== "none" &&
    !hasCredential &&
    !PUBLIC_PATHS.has(pathname)
  ) {
    return <SignInScreen />;
  }
  return (
    <AppFrame>
      <PageErrorBoundary key={pathname}>
        <Outlet />
      </PageErrorBoundary>
    </AppFrame>
  );
}

function NotFound() {
  return (
    <PageMessage
      title="Page not found"
      line="Nothing in StudyLoop has this address."
      action={<Button asChild><Link to="/home">Go to Studies</Link></Button>}
    />
  );
}

export default function App() {
  return (
    <Suspense fallback={<PageFallback />}>
      <Routes>
        <Route path="/" element={<Navigate to="/home" replace />} />
        {/* A real address for signing in, so a public page has somewhere to
            send someone that can carry them back afterwards (?next=). Outside
            `Shell`: the whole point is that it renders without a credential,
            and once there is one it forwards rather than framing an app the
            visitor has already left. */}
        <Route path="/signin" element={<SignInScreen />} />
        <Route element={<Shell />}>
          <Route path="/home" element={<Studies />} />
          {/* The template collection is shared by every study. */}
          <Route path="/repertoire" element={<Templates />} />
          <Route path="/settings" element={<Settings />} />
          <Route path="/studies/:id" element={<StudyHome />} />
          <Route path="*" element={<NotFound />} />
        </Route>
      </Routes>
    </Suspense>
  );
}
