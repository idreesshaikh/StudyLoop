import { useId, useState } from "react";
import { Navigate, useSearchParams } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Field } from "@/components/ui/field";
import { StudyLoopMark } from "@/components/brand/StudyLoopMark";
import { useAuth } from "@/lib/auth.tsx";
import { safeNext } from "@/lib/returnTo";
import { useScreenTitle } from "@/lib/useDocumentTitle";

/* The sign-in gate (FR-OPS-5). `Shell` (App.tsx) renders this instead of the
 * app shell when the server runs in token mode and no token is stored. */
export function SignInScreen() {
  const { hasCredential, resolving } = useAuth();
  const [searchParams] = useSearchParams();
  const next = safeNext(searchParams.get("next"));
  useScreenTitle("Sign in");

  /* Wait for auth to resolve, then replace the sign-in URL with its saved return path. */
  if (!resolving && hasCredential) {
    return <Navigate to={next} replace />;
  }

  return (
    <main className="h-dvh overflow-y-auto">
      <div className="mx-auto flex min-h-full w-full max-w-narrow flex-col justify-center gap-8 px-6 py-10">
        <div className="flex flex-col items-center gap-4 text-center">
          <StudyLoopMark size={56} />
          <h1 className="type-title text-text">Sign in to StudyLoop</h1>
        </div>
        <TokenForm />
      </div>
    </main>
  );
}

function TokenForm() {
  const { signInWithToken } = useAuth();
  const [token, setToken] = useState("");
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState("");
  const fieldId = useId();

  return (
    <form
      className="form-stack"
      onSubmit={async (e) => {
        e.preventDefault();
        if (!token.trim() || checking) return;
        setChecking(true);
        setError("");
        try {
          await signInWithToken(token);
        } catch (error) {
          setError(error instanceof Error ? error.message : "Could not sign in. Try again.");
        } finally {
          setChecking(false);
        }
      }}
    >
      {/* A visible label and a stated source: the hint answers the one question
        * anyone has here, which is where the token comes from. */}
      <Field
        id={fieldId}
        label="Session token"
        required
        announceError
        error={error}
        hint="Ask the person who runs this StudyLoop server for your token."
      >
        <Input
          type="password"
          autoComplete="current-password"
          value={token}
          readOnly={checking}
          onChange={(e) => {
            setToken(e.target.value);
            setError("");
          }}
        />
      </Field>
      <Button type="submit" disabled={!token.trim()} busy={checking}>
        Sign in
      </Button>
    </form>
  );
}
