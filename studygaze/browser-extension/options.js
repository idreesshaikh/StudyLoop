"use strict";
(() => {
  // src/options.ts
  var studyOrigins = [];
  var tokenInput = document.getElementById("token");
  var portInput = document.getElementById("port");
  var statusEl = document.getElementById("status");
  var statusDetail = document.getElementById("status-detail");
  var accessEl = document.getElementById("access");
  var domainsEl = document.getElementById("domains");
  var savedEl = document.getElementById("saved");
  var grantButton = document.getElementById("grant");
  var revokeButton = document.getElementById("revoke");
  var STATUS = {
    connected: "Connected to StudyGaze",
    connecting: "Connecting to StudyGaze\u2026",
    disconnected: "StudyGaze is not reachable",
    "no-token": "No token yet",
    "auth-failed": "StudyGaze could not be verified",
    "token-rejected": "StudyGaze rejected the token",
    "handshake-timeout": "StudyGaze did not answer",
    replaced: "Connected in another Chrome profile"
  };
  async function refreshStatus() {
    const { bbStatus, bbDetail } = await chrome.storage.local.get(["bbStatus", "bbDetail"]);
    statusEl.textContent = STATUS[bbStatus ?? ""] ?? "Not connected";
    statusDetail.textContent = bbDetail ?? "";
  }
  async function refreshAccess() {
    const { studyDomains } = await chrome.storage.local.get("studyDomains");
    const domains = studyDomains ?? [];
    studyOrigins = domains.flatMap((d) => [`http://*.${d}/*`, `https://*.${d}/*`]);
    const granted = !!domains.length && await chrome.permissions.contains({ origins: studyOrigins }).catch(() => false);
    domainsEl.textContent = domains.length ? domains.join(", ") : "StudyGaze sends them once connected.";
    accessEl.textContent = granted ? "Access granted" : domains.length ? "Not granted, so the browser can\u2019t be recorded" : "No study sites yet";
    grantButton.hidden = granted || !domains.length;
    revokeButton.hidden = !(await chrome.permissions.getAll()).origins?.length;
  }
  async function load() {
    const { token, port } = await chrome.storage.local.get({ token: "", port: 8765 });
    tokenInput.value = token;
    portInput.value = String(port);
    await Promise.all([refreshStatus(), refreshAccess()]);
  }
  document.getElementById("save").addEventListener("click", async () => {
    await chrome.storage.local.set({ token: tokenInput.value.trim(), port: Number(portInput.value) || 8765 });
    savedEl.textContent = "Saved";
    window.setTimeout(() => {
      savedEl.textContent = "";
    }, 1600);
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
})();
