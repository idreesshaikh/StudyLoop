import { json, request } from "./http";

/** What the Settings page shows. A key never comes back, only whether there is one. */
export interface Preferences {
  /** Whether this browser runs on the server's own computer, whose settings these are. */
  editable: boolean;
  assistant: { connected: boolean; model: string; baseUrl: string; hasKey: boolean };
  /** `filling`: this server fetches published studies by itself. */
  papers: { hasKey: boolean; papers: number; venuesRead: number; updated: string | null; filling: boolean };
}

export interface Provider {
  id: string;
  name: string;
  baseUrl: string;
  /** Where to get a key; none for a program on this computer. */
  keys?: string;
  /** The model rehearsed most with StudyLoop's own conversations. */
  recommended?: string;
}

export const PROVIDERS: Provider[] = [
  { id: "mistral", name: "Mistral", baseUrl: "https://api.mistral.ai/v1", keys: "https://console.mistral.ai/api-keys", recommended: "mistral-5-nano" },
  { id: "openai", name: "OpenAI", baseUrl: "https://api.openai.com/v1", keys: "https://platform.openai.com/api-keys" },
  { id: "gemini", name: "Google Gemini", baseUrl: "https://generativelanguage.googleapis.com/v1beta/openai", keys: "https://aistudio.google.com/apikey" },
  { id: "ollama", name: "Ollama, on this computer", baseUrl: "http://127.0.0.1:11434/v1" },
  { id: "lmstudio", name: "LM Studio, on this computer", baseUrl: "http://127.0.0.1:1234/v1" },
  { id: "other", name: "Another provider", baseUrl: "" },
];

/** The provider at an address, "Another provider" for one that isn't listed. */
export function providerAt(baseUrl: string): Provider {
  const same = (url: string) => url.replace(/\/+$/, "").replace("localhost", "127.0.0.1");
  return PROVIDERS.find((provider) => provider.baseUrl && same(provider.baseUrl) === same(baseUrl)) ?? PROVIDERS[PROVIDERS.length - 1];
}

/** `key` stays out while the saved one is meant. */
interface ModelRoute {
  baseUrl: string;
  key?: string;
}

export const preferencesApi = {
  get: () => request<Preferences>("/preferences"),
  models: (route: ModelRoute, signal?: AbortSignal) => request<{ models: string[] }>("/preferences/models", json("POST", route, signal)),
  /** Tries the model on a real planning step first; it is saved only if it manages. */
  connect: (route: ModelRoute & { model: string }) => request<Preferences>("/preferences/assistant", json("PUT", route)),
  disconnect: () => request<Preferences>("/preferences/assistant", { method: "DELETE" }),
  savePapersKey: (key: string) => request<Preferences>("/preferences/papers", json("PUT", { key })),
};
