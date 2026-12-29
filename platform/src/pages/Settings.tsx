import { useEffect, useRef, useState, useSyncExternalStore, type FormEvent, type ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";
import { ExternalLink } from "lucide-react";
import { PageHeader } from "@/components/shell/PageHeader";
import { Button } from "@/components/ui/button";
import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { ActionError, Loading, Notice } from "@/components/ui/notice";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { Select } from "@/components/ui/select";
import { announce } from "@/lib/announce";
import { useAuth } from "@/lib/auth.tsx";
import { preferencesApi, providerAt, PROVIDERS, type Preferences } from "@/lib/preferencesApi";
import { applyTheme, getTheme, subscribeTheme, THEMES } from "@/lib/theme";
import { plainErrorMessage } from "@/lib/uiText";

/** What belongs to the researcher rather than to one study. */
export function Settings() {
  const { config, signOut, hasCredential } = useAuth();
  const theme = useSyncExternalStore(subscribeTheme, getTheme, getTheme);
  const [saved, setSaved] = useState<Preferences | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let active = true;
    preferencesApi.get()
      .then((preferences) => { if (active) { setSaved(preferences); setFailed(false); } })
      .catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [attempt]);

  return (
    <div className="mx-auto flex max-w-work flex-col gap-section p-gutter">
      <PageHeader level={1} title="Settings" />
      {failed && <Notice kind="problem" onRetry={() => setAttempt((n) => n + 1)}>The settings couldn’t be loaded. Check the connection and try again.</Notice>}
      {!saved && !failed && <Loading>Loading settings…</Loading>}
      {saved && <Assistant saved={saved} onSaved={setSaved} />}
      {saved && <Papers saved={saved} onSaved={setSaved} />}
      <Section title="Appearance">
        <SegmentedControl aria-label="Appearance" className="self-start" value={theme} onChange={applyTheme} options={THEMES} />
      </Section>
      {config.mode !== "none" && hasCredential && (
        <Section title="Account">
          <Button variant="secondary" className="self-start" onClick={signOut}>Sign out</Button>
        </Section>
      )}
    </div>
  );
}

function Section({ title, about, children }: { title: string; about?: ReactNode; children: ReactNode }) {
  return (
    <section className="grid gap-x-12 gap-y-4 md:grid-cols-[minmax(0,1fr)_minmax(0,2fr)]">
      <div className="flex max-w-narrow flex-col gap-1">
        <h2 className="type-section text-text">{title}</h2>
        {about && <p className="type-note text-text-muted">{about}</p>}
      </div>
      <div className="flex max-w-narrow flex-col">{children}</div>
    </section>
  );
}

const SET_BY_SERVER = "The person who runs this server sets this.";

function Assistant({ saved, onSaved }: { saved: Preferences; onSaved: (next: Preferences) => void }) {
  const { connected, hasKey } = saved.assistant;
  const from = (useLocation().state as { from?: string } | null)?.from;
  const start = connected ? providerAt(saved.assistant.baseUrl) : PROVIDERS[0];
  const [provider, setProvider] = useState(start);
  const [address, setAddress] = useState(connected && start.id === "other" ? saved.assistant.baseUrl : "");
  const [key, setKey] = useState("");
  const [model, setModel] = useState(connected ? saved.assistant.model : start.recommended ?? "");
  const [models, setModels] = useState<string[]>([]);
  const [listing, setListing] = useState(false);
  const [busy, setBusy] = useState<"connect" | "disconnect" | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const keyField = useRef<HTMLInputElement>(null);

  const baseUrl = provider.id === "other" ? address.trim() : provider.baseUrl;
  const local = /^http:\/\/(127\.0\.0\.1|localhost)\b/.test(baseUrl);
  const keyKept = connected && hasKey && baseUrl === saved.assistant.baseUrl;
  const route = { baseUrl, ...(key.trim() || !keyKept ? { key: key.trim() } : {}) };
  const reachable = Boolean(baseUrl) && (local || keyKept || Boolean(key.trim()));
  const changed = !connected || Boolean(key.trim()) || baseUrl !== saved.assistant.baseUrl || model !== saved.assistant.model;

  /* The provider's own list of models, once it can be asked. */
  useEffect(() => {
    if (!saved.editable || !reachable) return setModels([]);
    const asking = new AbortController();
    setListing(true);
    const typing = window.setTimeout(() => {
      preferencesApi.models(route, asking.signal)
        .then(({ models: offered }) => {
          setModels(offered);
          setProblem(null);
          setModel((current) => (offered.includes(current) ? current : provider.recommended && offered.includes(provider.recommended) ? provider.recommended : ""));
        })
        .catch((error) => {
          if (asking.signal.aborted) return;
          setModels([]);
          setProblem(plainErrorMessage(error, "The provider’s models couldn’t be listed. Type the model’s name."));
        })
        .finally(() => { if (!asking.signal.aborted) setListing(false); });
    }, 400);
    return () => {
      window.clearTimeout(typing);
      asking.abort();
      setListing(false);
    };
  }, [baseUrl, key, keyKept, saved.editable]);

  if (!saved.editable) {
    return (
      <Section title="Assistant" about={connected ? `Plans studies with you, using ${saved.assistant.model}.` : "There is no assistant on this server."}>
        <p className="type-note text-text-muted">{SET_BY_SERVER}</p>
      </Section>
    );
  }

  function choose(id: string) {
    const next = PROVIDERS.find((other) => other.id === id) ?? PROVIDERS[0];
    setProvider(next);
    setModels([]);
    setKey("");
    setProblem(null);
    setModel(next.baseUrl === saved.assistant.baseUrl ? saved.assistant.model : next.recommended ?? "");
  }

  async function run(what: "connect" | "disconnect", act: () => Promise<Preferences>, said: string) {
    setBusy(what);
    setProblem(null);
    try {
      onSaved(await act());
      setKey("");
      announce(said);
    } catch (error) {
      setProblem(plainErrorMessage(error, "That didn’t work. Try again."));
    }
    setBusy(null);
  }

  function connect(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    if (!reachable && !local) {
      setProblem(provider.id === "other" && !baseUrl ? "Enter the provider’s address." : "Paste the key that this provider gave you.");
      return keyField.current?.focus();
    }
    void run("connect", () => preferencesApi.connect({ ...route, model }), `Connected to ${model}.`);
  }

  return (
    <Section title="Assistant" about="Plans studies with you in a conversation. It needs a language model of your choice.">
      <form className="flex flex-col gap-2" onSubmit={connect}>
        <Field label="Provider">
          <Select value={provider.id} onValueChange={choose} options={PROVIDERS.map(({ id, name }) => ({ value: id, label: name }))} />
        </Field>
        {provider.id === "other" && (
          <Field label="Address" hint="Of an API that works like OpenAI’s, ending in /v1.">
            <Input type="url" spellCheck={false} autoComplete="off" placeholder="https://" value={address} onChange={(e) => setAddress(e.target.value)} />
          </Field>
        )}
        {(provider.keys || (provider.id === "other" && !local)) && (
          <Field
            label="Key"
            hint="Kept on this computer and sent only to this provider."
            action={provider.keys && (
              <a className="link inline-flex items-center gap-1 type-note" href={provider.keys} target="_blank" rel="noreferrer">
                Get a key
                <ExternalLink className="size-3.5" aria-label="(opens in a new tab)" />
              </a>
            )}
          >
            <Input ref={keyField} type="password" spellCheck={false} autoComplete="off" placeholder={keyKept ? "Saved" : ""} value={key} onChange={(e) => setKey(e.target.value)} />
          </Field>
        )}
        <Field label="Model" hint={provider.recommended && `${provider.recommended} is the one tested most.`}>
          {models.length > 0
            ? <Select value={model} onValueChange={setModel} placeholder="Choose a model" options={models.map((name) => ({ value: name, label: name }))} />
            : <Input spellCheck={false} autoComplete="off" value={model} placeholder={listing ? "Loading models…" : ""} onChange={(e) => setModel(e.target.value)} />}
        </Field>
        <div className="flex min-h-10 flex-wrap items-center justify-end gap-3">
          {problem ? <ActionError>{problem}</ActionError> : (
            <p className="min-w-0 flex-1 type-note text-text-muted">
              {busy === "connect" ? "Trying the model on a test message…" : connected && !changed ? "Connected." : ""}
            </p>
          )}
          {connected && !changed && <Button type="button" variant="secondary" busy={busy === "disconnect"} onClick={() => void run("disconnect", preferencesApi.disconnect, "Disconnected.")}>Disconnect</Button>}
          {connected && !changed
            ? from && <Button asChild><Link to={from}>Back to the study</Link></Button>
            : <Button type="submit" busy={busy === "connect"} aria-disabled={model && !busy ? undefined : true}>Connect</Button>}
        </div>
      </form>
    </Section>
  );
}

function Papers({ saved, onSaved }: { saved: Preferences; onSaved: (next: Preferences) => void }) {
  const { hasKey, papers, venuesRead, updated, filling } = saved.papers;
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  async function save(next: string) {
    setBusy(true);
    setProblem(null);
    try {
      onSaved(await preferencesApi.savePapersKey(next));
      setKey("");
      announce(next ? "Key saved." : "Key removed.");
    } catch (error) {
      setProblem(plainErrorMessage(error, "The key couldn’t be saved. Try again."));
    }
    setBusy(false);
  }

  return (
    <Section
      title="Literature"
      about={papers > 0
        ? `${papers.toLocaleString("en")} published studies${venuesRead ? ` from ${venuesRead} journals and conferences` : ""}${updated ? `, up to date since ${new Date(updated).toLocaleDateString("en", { day: "numeric", month: "long" })}` : ""}.`
        : filling ? "StudyLoop is filling its library of published studies. This takes about ten minutes."
          : "This server keeps no library of published studies."}
    >
      {saved.editable && (
        <form className="flex flex-col gap-2" onSubmit={(event) => { event.preventDefault(); if (key.trim() && !busy) void save(key.trim()); }}>
          <Field
            label="Semantic Scholar key"
            hint="Optional. Searches work without one, but can be slow at busy times."
            action={
              <a className="link inline-flex items-center gap-1 type-note" href="https://www.semanticscholar.org/product/api#api-key-form" target="_blank" rel="noreferrer">
                Get a key
                <ExternalLink className="size-3.5" aria-label="(opens in a new tab)" />
              </a>
            }
          >
            <Input type="password" spellCheck={false} autoComplete="off" placeholder={hasKey ? "Saved" : ""} value={key} onChange={(e) => setKey(e.target.value)} />
          </Field>
          <div className="flex min-h-10 flex-wrap items-center justify-end gap-3">
            <ActionError>{problem}</ActionError>
            {hasKey && !key.trim()
              ? <Button type="button" variant="secondary" busy={busy} onClick={() => void save("")}>Remove key</Button>
              : <Button type="submit" variant="secondary" busy={busy} aria-disabled={key.trim() ? undefined : true}>Save key</Button>}
          </div>
        </form>
      )}
    </Section>
  );
}
