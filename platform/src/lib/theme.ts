/* Theme control. Light is the default; Dark is an explicit choice, and
 * "Automatic" follows the computer's appearance and keeps following it while
 * the app is open. The choice persists, and a pre-paint inline script in index.html
 * resolves it before first paint so there's no flash. */
export type Theme = "system" | "light" | "dark";

export const THEMES: { value: Theme; label: string }[] = [
  { value: "light", label: "Light" },
  { value: "dark", label: "Dark" },
  { value: "system", label: "Automatic" },
];

const KEY = "platform-theme";

/* The menu reads the applied theme live instead of keeping a copy. */
const listeners = new Set<() => void>();

function parseTheme(value: unknown): Theme {
  return value === "dark" || value === "system" ? value : "light";
}

export function getTheme(): Theme {
  try {
    return parseTheme(localStorage.getItem(KEY));
  } catch {
    return "light";
  }
}

export function subscribeTheme(onChange: () => void): () => void {
  listeners.add(onChange);
  return () => {
    listeners.delete(onChange);
  };
}

const prefersDark = () => window.matchMedia("(prefers-color-scheme: dark)");

function paint(theme: Theme) {
  const dark = theme === "dark" || (theme === "system" && prefersDark().matches);
  const root = document.documentElement;
  root.setAttribute("data-theme", dark ? "dark" : "light");
  /* The browser's own bar matches the ground, whichever theme is showing. */
  const ground = getComputedStyle(root).getPropertyValue("--ground").trim();
  if (!ground) return;
  document
    .querySelectorAll<HTMLMetaElement>('meta[name="theme-color"]')
    .forEach((meta) => { meta.content = ground; });
}

export function applyTheme(theme: Theme) {
  try {
    localStorage.setItem(KEY, theme);
  } catch {
    /* Storage denied: the theme still applies for this visit. */
  }
  paint(theme);
  for (const notify of listeners) notify();
}

/** Keeps "Automatic" in step when the computer switches appearance. */
export function followSystemTheme() {
  prefersDark().addEventListener("change", () => {
    if (getTheme() === "system") paint("system");
  });
}
