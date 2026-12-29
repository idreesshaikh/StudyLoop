/// <reference types="chrome" />

let studyOrigins: string[] = [];
const tokenInput = document.getElementById("token") as HTMLInputElement;
const portInput = document.getElementById("port") as HTMLInputElement;
const statusEl = document.getElementById("status") as HTMLElement;
const statusDetail = document.getElementById("status-detail") as HTMLElement;
const accessEl = document.getElementById("access") as HTMLSpanElement;
const domainsEl = document.getElementById("domains") as HTMLElement;
const savedEl = document.getElementById("saved") as HTMLSpanElement;
const grantButton = document.getElementById("grant") as HTMLButtonElement;
const revokeButton = document.getElementById("revoke") as HTMLButtonElement;

// What background.ts reports in bbStatus, said for the researcher.
const STATUS: Record<string, string> = {
  connected: "Connected to StudyGaze",
  connecting: "Connecting to StudyGaze…",
  disconnected: "StudyGaze is not reachable",
  "no-token": "No token yet",
  "auth-failed": "StudyGaze could not be verified",
  "token-rejected": "StudyGaze rejected the token",
  "handshake-timeout": "StudyGaze did not answer",
  replaced: "Connected in another Chrome profile",
};

async function refreshStatus() {
  const { bbStatus, bbDetail } = await chrome.storage.local.get<{ bbStatus?: string; bbDetail?: string }>(["bbStatus", "bbDetail"]);
  statusEl.textContent = STATUS[bbStatus ?? ""] ?? "Not connected";
  statusDetail.textContent = bbDetail ?? "";
}

async function refreshAccess() {
  const { studyDomains } = await chrome.storage.local.get<{ studyDomains?: string[] }>("studyDomains");
  const domains = studyDomains ?? [];
  studyOrigins = domains.flatMap(d => [`http://*.${d}/*`, `https://*.${d}/*`]);
  const granted = !!domains.length && await chrome.permissions.contains({ origins: studyOrigins }).catch(() => false);
  domainsEl.textContent = domains.length ? domains.join(", ") : "StudyGaze sends them once connected.";
  accessEl.textContent = granted ? "Access granted" : domains.length ? "Not granted, so the browser can’t be recorded" : "No study sites yet";
  grantButton.hidden = granted || !domains.length;
  revokeButton.hidden = !(await chrome.permissions.getAll()).origins?.length;
}

async function load() {
  const { token, port } = await chrome.storage.local.get<{ token: string; port: number }>({ token: "", port: 8765 });
  tokenInput.value = token;
  portInput.value = String(port);
  await Promise.all([refreshStatus(), refreshAccess()]);
}

document.getElementById("save")!.addEventListener("click", async () => {
  // background.ts connects again when these change.
  await chrome.storage.local.set({ token: tokenInput.value.trim(), port: Number(portInput.value) || 8765 });
  savedEl.textContent = "Saved";
  window.setTimeout(() => { savedEl.textContent = ""; }, 1600);
});

grantButton.addEventListener("click", async () => {
  try {
    await chrome.permissions.request({ origins: studyOrigins });
    await refreshAccess();
  } catch (error) {
    accessEl.textContent = `Could not grant access: ${error instanceof Error ? error.message : String(error)}`;
  }
});

revokeButton.addEventListener("click", async () => {
  try {
    const { origins } = await chrome.permissions.getAll();
    if (origins?.length) await chrome.permissions.remove({ origins });
    await refreshAccess();
  } catch (error) {
    accessEl.textContent = `Could not revoke access: ${error instanceof Error ? error.message : String(error)}`;
  }
});

chrome.storage.onChanged.addListener((changes, area) => {
  if (area === "local" && changes.studyDomains) void refreshAccess();
  if (area === "local" && (changes.bbStatus || changes.bbDetail)) void refreshStatus();
});

load();
