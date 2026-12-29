/* The one way the app talks to the StudyLoop server. Every client (`api`,
 * `studyApi`, `conversationApi`, `templatesApi`) sends through here, so a
 * failure always arrives as a sentence a researcher can act on: never a status
 * phrase, a stack trace or `[object Object]`. */

/** The server answered, and said no. `message` is always a full sentence.
 * `fromServer` is false when the server gave no reason of its own and the
 * sentence was chosen from the status; callers that know what was being done
 * can say that instead. */
export class ApiError extends Error {
  status: number;
  fromServer: boolean;
  constructor(status: number, message: string, fromServer = true) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.fromServer = fromServer;
  }
}

/** The server is unreachable, or something else answered in its place. */
class OfflineError extends Error {
  constructor() {
    super("Can’t reach the StudyLoop server. Check your connection and try again.");
    this.name = "OfflineError";
  }
}

/** The bearer token entered at sign-in, read for every request so signing in
 * or out takes effect without a reload. */
async function getAuthToken(): Promise<string | null> {
  return localStorage.getItem("middleware.token");
}

async function authHeaders(): Promise<Record<string, string>> {
  const token = await getAuthToken();
  return token ? { Authorization: `Bearer ${token}` } : {};
}

/** Told whenever the server answers 401: the auth layer shows the sign-in
 * screen, so no page has to handle it. */
const unauthorizedListeners = new Set<() => void>();

export function onUnauthorized(listener: () => void): () => void {
  unauthorizedListeners.add(listener);
  return () => unauthorizedListeners.delete(listener);
}

function notifyUnauthorized(): void {
  unauthorizedListeners.forEach((listener) => listener());
}

/** What a status means to a researcher, when the server gives no reason. */
function statusSentence(status: number): string {
  if (status === 401) return "Your session has ended. Sign in again.";
  if (status === 403) return "You don’t have access to this.";
  if (status === 404) return "This couldn’t be found. It may have been deleted.";
  if (status === 409) return "This was changed somewhere else. Reload the page and try again.";
  if (status === 413) return "This file is too large.";
  if (status === 422) return "Something entered here isn’t valid. Check it and try again.";
  if (status === 429) return "Too many requests. Wait a few seconds and try again.";
  if (status >= 500) return "The StudyLoop server had a problem. Try again in a moment.";
  return "The request couldn’t be completed. Try again.";
}

/** Names of HTTP statuses are plumbing, not reasons. */
const STATUS_PHRASE = /^(bad request|unauthorized|forbidden|not found|method not allowed|conflict|unprocessable (entity|content)|too many requests|internal server error|bad gateway|service unavailable|gateway time-?out)\.?$/i;

/** FastAPI sends a sentence, or a list of validation problems. */
function serverSentence(detail: unknown): string {
  const parts =
    typeof detail === "string"
      ? [detail]
      : Array.isArray(detail)
        ? detail.flatMap((entry) => (typeof entry?.msg === "string" ? [entry.msg as string] : []))
        : [];
  const text = [...new Set(parts.map((part) => part.replace(/^Value error,\s*/, "").trim()))]
    .filter(Boolean)
    .slice(0, 3)
    .join(" ");
  return STATUS_PHRASE.test(text) ? "" : text;
}

async function responseError(res: Response): Promise<ApiError | OfflineError> {
  // A dev server's page fallback answers an API-shaped request with an HTML
  // 404 when the real server is not running. The server's own 404s are JSON.
  const json = (res.headers.get("content-type") ?? "").toLowerCase().includes("json");
  if (res.status === 404 && !json) return new OfflineError();
  let detail: unknown;
  try {
    detail = (await res.json())?.detail;
  } catch {
    /* A proxy's own error page. */
  }
  if (res.status === 401) notifyUnauthorized();
  const sentence = serverSentence(detail);
  return new ApiError(res.status, sentence || statusSentence(res.status), Boolean(sentence));
}

/** Send a request and return the response, or throw a readable error. A
 * request the caller cancelled rejects with its AbortError. */
export async function send(path: string, init: RequestInit = {}): Promise<Response> {
  let res: Response;
  try {
    res = await fetch(path, {
      ...init,
      headers: { ...(await authHeaders()), ...(init.headers as Record<string, string> | undefined) },
      credentials: "include",
    });
  } catch (error) {
    if (init.signal?.aborted) throw error;
    throw new OfflineError();
  }
  if (!res.ok) throw await responseError(res);
  return res;
}

/** Send a request and read its JSON answer. */
export async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await send(path, init);
  if (res.status === 204) return undefined as T;
  try {
    return (await res.json()) as T;
  } catch (error) {
    if (init.signal?.aborted) throw error;
    // A 200 that isn't JSON came from something other than the server.
    throw new OfflineError();
  }
}

/** Options for sending `body` as JSON. */
export function json(method: string, body: unknown, signal?: AbortSignal): RequestInit {
  return {
    method,
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
    signal,
  };
}

/** Fetch a text file. */
export const text = async (path: string): Promise<string> => (await send(path)).text();

/** Fetch a file and hand it to the browser's download flow, under the name the server gives it. */
export async function saveFile(path: string): Promise<void> {
  const res = await send(path);
  const url = URL.createObjectURL(await res.blob());
  try {
    const link = document.createElement("a");
    link.href = url;
    link.download = res.headers.get("content-disposition")?.match(/filename="([^"]+)"/)?.[1] ?? "";
    link.click();
  } finally {
    URL.revokeObjectURL(url);
  }
}
