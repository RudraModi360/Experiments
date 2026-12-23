/* ============================================================
   CONTEXT//AGENT -- frontend logic
   Vanilla JS, no build step. Talks to the FastAPI backend:
     POST /api/chat (SSE)  |  /api/chat/stop  |  /api/sessions
   One assistant turn renders as:
     [collapsible Activity block: subtask steps timeline]
     [final answer text block]
   ============================================================ */
"use strict";

const $ = (sel) => document.querySelector(sel);

const els = {
  sidebar: $("#sidebar"),
  sessionList: $("#session-list"),
  messages: $("#messages"),
  emptyState: $("#empty-state"),
  composer: $("#composer"),
  input: $("#input"),
  send: $("#btn-send"),
  statusPill: $("#status-pill"),
  chatTitle: $("#chat-title"),
  btnNew: $("#btn-new"),
  btnTheme: $("#btn-theme"),
  btnThemeLabel: $("#btn-theme-label"),
  btnSearchChats: $("#btn-search-chats"),
  chatSearchWrap: $("#chat-search-wrap"),
  chatSearch: $("#chat-search"),
  btnSidebarToggle: $("#btn-sidebar-toggle"),
  btnSidebarReopen: $("#btn-sidebar-reopen"),
  btnMenu: $("#btn-menu"),
  settingsModal: $("#settings-modal"),
  btnSettings: $("#btn-settings"),
  btnSettingsClose: $("#btn-settings-close"),
  btnSettingsSave: $("#btn-settings-save"),
  btnTest: $("#btn-test"),
  testResult: $("#test-result"),
  setProvider: $("#set-provider"),
  setEndpoint: $("#set-endpoint"),
  setModel: $("#set-model"),
  setVisionModel: $("#set-vision-model"),
  setApikey: $("#set-apikey"),
  setKeyState: $("#set-key-state"),
  setEndpointHint: $("#set-endpoint-hint"),
  setModelHint: $("#set-model-hint"),
  setApikeyField: $("#set-apikey-field"),
  planPanel: $("#plan-panel"),
  providerBadge: $("#provider-badge"),
  providerBadgeText: $("#provider-badge-text"),
  ctxRing: $("#ctx-ring"),
  ctxRingFg: $("#ctx-ring-fg"),
  ctxRingTok: $("#ctx-ring-tok"),
  ctxRingTip: $("#ctx-ring-tip"),
  effortWrap: $("#effort-wrap"),
  btnEffort: $("#btn-effort"),
  effortMenu: $("#effort-menu"),
  effortLabel: $("#effort-label"),
  effortDesc: $("#effort-desc"),
  btnAttach: $("#btn-attach"),
  fileInput: $("#file-input"),
  attachStrip: $("#attach-strip"),
};

const state = {
  busy: false,
  activeSid: null,
  sessions: [],
  controller: null, // AbortController for the active SSE stream
  pendingImages: [], // [{name, dataUrl}] staged in the composer, sent with next message
};

/* ------------------------------ theme ------------------------------ */

function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  localStorage.setItem("ca-theme", theme);
  // The footer button holds SVG icons + a label span; never clobber its
  // innerHTML (that would drop the icons).
  if (els.btnThemeLabel) {
    els.btnThemeLabel.textContent = theme === "dark" ? "Light mode" : "Dark mode";
  }
}
applyTheme(localStorage.getItem("ca-theme") || "light");

els.btnTheme.addEventListener("click", () => {
  const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  applyTheme(next);
});

/* ------------------------------ sidebar collapse ------------------------------ */

function applySidebarCollapsed(collapsed) {
  document.body.classList.toggle("sidebar-collapsed", collapsed);
  localStorage.setItem("ca-sidebar-collapsed", collapsed ? "1" : "0");
  if (els.btnSidebarReopen) els.btnSidebarReopen.classList.toggle("hidden", !collapsed);
}
applySidebarCollapsed(localStorage.getItem("ca-sidebar-collapsed") === "1");

if (els.btnSidebarToggle) {
  els.btnSidebarToggle.addEventListener("click", () => {
    applySidebarCollapsed(!document.body.classList.contains("sidebar-collapsed"));
  });
}
if (els.btnSidebarReopen) {
  els.btnSidebarReopen.addEventListener("click", () => applySidebarCollapsed(false));
}

/* ------------------------------ chat search ------------------------------ */

function toggleChatSearch(force) {
  const wrap = els.chatSearchWrap;
  if (!wrap) return;
  const show = force !== undefined ? force : wrap.classList.contains("hidden");
  wrap.classList.toggle("hidden", !show);
  if (els.btnSearchChats) els.btnSearchChats.classList.toggle("active", show);
  if (show) {
    els.chatSearch.focus();
  } else {
    els.chatSearch.value = "";
    renderSessions();
  }
}

if (els.btnSearchChats) {
  els.btnSearchChats.addEventListener("click", () => toggleChatSearch());
}
if (els.chatSearch) {
  els.chatSearch.addEventListener("input", renderSessions);
  els.chatSearch.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { e.preventDefault(); toggleChatSearch(false); }
  });
}

/* ------------------------------ markdown ------------------------------ */

marked.setOptions({ breaks: true, gfm: true });

function renderMarkdown(text) {
  try {
    return marked.parse(text || "");
  } catch {
    return escapeHtml(text || "");
  }
}

function escapeHtml(text) {
  const div = document.createElement("div");
  div.textContent = text;
  return div.innerHTML;
}

/* ------------------------------ mojibake repair ------------------------------ */
/* Older sessions can contain double- or triple-encoded UTF-8 (real UTF-8
   bytes decoded as latin-1/cp1252, then re-encoded as UTF-8), which renders
   as unreadable runs. Repair works on runs of suspicious chars: map each
   char back to a byte (latin-1 + cp1252 specials), decode as UTF-8, repeat
   until stable. Unrecoverable fragments are dropped; clean text is untouched.
   Mirrors fix_mojibake() in context_agent/web/runtime.py. */

const CP1252_SPECIAL = {
  0x20AC: 0x80, 0x201A: 0x82, 0x0192: 0x83, 0x201E: 0x84, 0x2026: 0x85,
  0x2020: 0x86, 0x2021: 0x87, 0x02C6: 0x88, 0x2030: 0x89, 0x0160: 0x8A,
  0x2039: 0x8B, 0x0152: 0x8C, 0x017D: 0x8E, 0x2018: 0x91, 0x2019: 0x92,
  0x201C: 0x93, 0x201D: 0x94, 0x2022: 0x95, 0x2013: 0x96, 0x2014: 0x97,
  0x02DC: 0x98, 0x2122: 0x99, 0x0161: 0x9A, 0x203A: 0x9B, 0x0153: 0x9C,
  0x017E: 0x9E, 0x0178: 0x9F,
};

const MOJI_RUN = /[\u00c2-\u00f5][\u0080-\u00bf\u2013\u2014\u2018-\u201f\u2020-\u2026\u20ac\u201a\u0192\u2021\u02c6\u2030\u0160\u2039\u0152\u017d\u2022\u2122\u0161\u203a\u0153\u017e\u0178\u00a0-\u00ff]*|[\u0080-\u009f]+/g;
const MOJI_RESIDUAL = /[\u0080-\u009f]|[\u00c2-\u00f5][\u0080-\u00bf\u2013\u2014\u2018-\u201f\u2020-\u2026\u20ac\u201a\u0192\u2021\u02c6\u2030\u0160\u2039\u0152\u017d\u2022\u2122\u0161\u203a\u0153\u017e\u0178]/;

function runToBytes(run) {
  const out = [];
  for (const ch of run) {
    const cp = ch.codePointAt(0);
    if (cp <= 0xff) out.push(cp);
    else if (CP1252_SPECIAL[cp] !== undefined) out.push(CP1252_SPECIAL[cp]);
    else return null;
  }
  return out;
}

function fixRun(run) {
  let cur = run;
  for (let i = 0; i < 4; i++) {
    const bytes = runToBytes(cur);
    if (bytes === null) break;
    let fixed;
    try {
      fixed = new TextDecoder("utf-8", { fatal: true }).decode(new Uint8Array(bytes));
    } catch {
      break;
    }
    if (fixed === cur) break;
    cur = fixed;
  }
  // Drop C1 control chars that survive (never legitimate in chat text).
  cur = cur.replace(/[\u0080-\u009f]/g, "");
  if (MOJI_RESIDUAL.test(cur)) return ""; // unrecoverable fragment: drop it
  return cur;
}

function fixText(s) {
  if (typeof s !== "string" || !s) return s;
  if (!MOJI_RUN.test(s)) return s;
  MOJI_RUN.lastIndex = 0;
  return s.replace(MOJI_RUN, (run) => fixRun(run));
}

function prettyJson(value) {
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value ?? "");
  }
}

/* ------------------------------ shared UI bits ------------------------------ */

const BLOCKED_PREFIX = "[loop-guard BLOCKED]";
const STATUS_LABEL = { running: "running", ok: "ok", failed: "failed", blocked: "blocked", stopped: "stopped" };

/* Crisp inline SVG chevron (14x14, stroke 1.8) -- rotates when expanded. */
function chevronSvg() {
  return `<svg class="chev" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="9 18 15 12 9 6"></polyline></svg>`;
}

/* Crisp inline SVG icons (12x12, stroke 1.8) for the message action bar. */
function iconSvg(kind) {
  const paths = {
    copy: '<rect x="9" y="9" width="11" height="11" rx="2"></rect><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"></path>',
    edit: '<path d="M17 3a2.8 2.8 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z"></path>',
    check: '<polyline points="20 6 9 17 4 12"></polyline>',
    rename: '<path d="M12 20h9"></path><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"></path>',
    trash: '<polyline points="3 6 5 6 21 6"></polyline><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"></path>',
  };
  return `<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths[kind] || ""}</svg>`;
}

function hideEmptyState() {
  if (els.emptyState) els.emptyState.remove();
}

function scrollBottom(force) {
  const el = els.messages;
  const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 160;
  if (force || nearBottom) el.scrollTop = el.scrollHeight;
}

/* ---- copy / edit-prompt helpers ---- */

async function copyToClipboard(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    let ok = false;
    try { ok = document.execCommand("copy"); } catch { /* ignore */ }
    ta.remove();
    return ok;
  }
}

/* Compact icon button for the message action bar. */
function iconButton(kind, title) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "copy-btn";
  btn.title = title || kind;
  btn.setAttribute("aria-label", title || kind);
  btn.innerHTML = iconSvg(kind);
  return btn;
}

/* Copy button that copies getText() and flashes a checkmark for ~1.5s. */
function addCopyButton(getText) {
  const btn = iconButton("copy", "Copy");
  btn.addEventListener("click", async () => {
    await copyToClipboard(getText() || "");
    btn.innerHTML = iconSvg("check") + "<span>Copied</span>";
    btn.classList.add("copied");
    setTimeout(() => {
      btn.innerHTML = iconSvg("copy");
      btn.classList.remove("copied");
    }, 1500);
  });
  return btn;
}

/* Remove the last user row and everything after it (its assistant turn,
   stats lines) so an edited prompt replaces the exchange in place. */
function removeLastExchange() {
  const rows = els.messages.querySelectorAll(".msg-row.user");
  const last = rows[rows.length - 1];
  if (!last) return;
  let node = last;
  while (node) {
    const next = node.nextSibling;
    node.remove();
    node = next;
  }
}

/* ---- inline prompt editing (Save & Regenerate) ---- */

function cancelInlineEdit() {
  const editing = els.messages.querySelector(".msg-row.user.editing");
  if (editing) renderUserRow(editing, editing.dataset.prompt || "",
    Number(editing.dataset.turnIndex || 0), false);
}

/* Replace the user bubble with an auto-sized textarea + compact actions. */
function startInlineEdit(row) {
  if (state.busy) return;
  if (els.messages.querySelector(".msg-row.user.editing")) return;
  const prompt = row.dataset.prompt || "";
  const turnIndex = Number(row.dataset.turnIndex || 0);
  row.classList.add("editing");
  row.innerHTML = `
    <div class="msg-col">
      <textarea class="edit-textarea" rows="1"></textarea>
      <div class="edit-actions">
        <button type="button" class="btn btn-primary edit-save">Save &amp; Regenerate</button>
        <button type="button" class="btn btn-ghost edit-cancel">Cancel</button>
        <span class="edit-hint">Ctrl/Cmd+Enter</span>
      </div>
    </div>`;
  const ta = row.querySelector(".edit-textarea");
  ta.value = prompt;
  const autosizeTa = () => {
    ta.style.height = "auto";
    ta.style.height = Math.min(ta.scrollHeight, 260) + "px";
  };
  ta.addEventListener("input", autosizeTa);
  autosizeTa();
  row.querySelector(".edit-cancel").addEventListener("click", cancelInlineEdit);
  row.querySelector(".edit-save").addEventListener("click", () => {
    submitInlineEdit(row, turnIndex);
  });
  ta.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
      e.preventDefault();
      submitInlineEdit(row, turnIndex);
    } else if (e.key === "Escape") {
      e.preventDefault();
      cancelInlineEdit();
    }
  });
  ta.focus();
  ta.setSelectionRange(ta.value.length, ta.value.length);
}

/* Stream the regenerated response into the exact spot of the edited turn. */
async function submitInlineEdit(row, turnIndex) {
  if (state.busy) return;
  const text = (row.querySelector(".edit-textarea").value || "").trim();
  if (!text) return;
  row.classList.remove("editing");
  renderUserRow(row, text, turnIndex, false);
  // Remove the old assistant response (and anything after this turn).
  let node = row.nextSibling;
  while (node) {
    const next = node.nextSibling;
    node.remove();
    node = next;
  }
  syncSendButton();
  setBusy(true);
  resetLiveTurn();
  startLiveTurn();
  try {
    const controller = new AbortController();
    state.controller = controller;
    const resp = await fetch("/api/chat/edit", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ turn_index: turnIndex, message: text }),
      signal: controller.signal,
    });
    if (!resp.ok) {
      let detail = `HTTP ${resp.status}`;
      try { detail = (await resp.json()).detail || detail; } catch { /* ignore */ }
      throw new Error(detail);
    }
    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let idx;
      while ((idx = buffer.indexOf("\n\n")) !== -1) {
        const chunk = buffer.slice(0, idx);
        buffer = buffer.slice(idx + 2);
        for (const line of chunk.split("\n")) {
          if (!line.startsWith("data: ")) continue;
          let event;
          try { event = JSON.parse(line.slice(6)); } catch { continue; }
          handleLiveEvent(event);
        }
      }
    }
  } catch (err) {
    if (err.name === "AbortError") {
      finishLiveActivity("Stopped after");
    } else {
      addErrorMessage(String(err.message || err));
    }
  } finally {
    state.controller = null;
    setBusy(false);
    refreshEditAffordance();
    scrollBottom(true);
  }
}

/* ---- response versioning (< n / m >) ---- */

function renderVersionSwitcher(row, active, count) {
  const col = row.querySelector(".msg-col");
  if (!col) return;
  let bar = col.querySelector(".version-bar");
  if (!bar) {
    bar = document.createElement("div");
    bar.className = "version-bar";
    col.appendChild(bar);
  }
  bar.innerHTML = "";
  if (!count || count < 2) return;
  const prev = document.createElement("button");
  prev.type = "button";
  prev.className = "ver-btn";
  prev.textContent = "<";
  prev.disabled = state.busy || active <= 0;
  prev.addEventListener("click", () => switchVersion(row, active - 1));
  const label = document.createElement("span");
  label.className = "ver-label";
  label.textContent = `${active + 1} / ${count}`;
  const next = document.createElement("button");
  next.type = "button";
  next.className = "ver-btn";
  next.textContent = ">";
  next.disabled = state.busy || active >= count - 1;
  next.addEventListener("click", () => switchVersion(row, active + 1));
  bar.appendChild(prev);
  bar.appendChild(label);
  bar.appendChild(next);
}

async function switchVersion(row, versionIndex) {
  if (state.busy) return;
  const turnIndex = Number(row.dataset.turnIndex || 0);
  const sid = state.activeSid;
  if (!sid) return;
  try {
    const resp = await fetch(`/api/sessions/${encodeURIComponent(sid)}/version`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ turn_index: turnIndex, version_index: versionIndex }),
    });
    if (!resp.ok) {
      let detail = `HTTP ${resp.status}`;
      try { detail = (await resp.json()).detail || detail; } catch { /* ignore */ }
      throw new Error(detail);
    }
    const data = await resp.json();
    // Swap this turn's prompt + response (and everything after) in place.
    let node = row.nextSibling;
    while (node) {
      const next = node.nextSibling;
      node.remove();
      node = next;
    }
    const userMsg = data.messages?.find((m) => m.role === "user");
    renderUserRow(row, userMsg?.content || row.dataset.prompt || "", turnIndex, true,
      userMsg?.image_urls);
    for (const msg of data.messages || []) {
      if (msg.role === "turn") renderReplayMessage(msg);
    }
    const entry = { active: versionIndex, count: Number(row.dataset.versionCount || 0) };
    renderVersionSwitcher(row, versionIndex, entry.count);
    if (data.title) {
      for (const s of state.sessions) if (s.sid === sid) s.title = data.title;
      renderSessions();
      els.chatTitle.textContent = data.title;
    }
    refreshSessions();
    scrollBottom(true);
  } catch (err) {
    addErrorMessage(String(err.message || err));
  }
}

/* ---- session rename ---- */

function startRenameSession(sid, titleEl) {
  const input = document.createElement("input");
  input.type = "text";
  input.className = "rename-input";
  input.value = titleEl.textContent || "";
  titleEl.replaceWith(input);
  input.focus();
  input.select();
  let done = false;
  const commit = async () => {
    if (done) return;
    done = true;
    const title = input.value.trim();
    if (title) {
      try {
        const resp = await fetch(`/api/sessions/${encodeURIComponent(sid)}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ title }),
        });
        if (resp.ok) {
          for (const s of state.sessions) if (s.sid === sid) s.title = title;
          if (sid === state.activeSid) els.chatTitle.textContent = title;
        }
      } catch { /* offline: keep local */ }
    }
    renderSessions();
  };
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); commit(); }
    else if (e.key === "Escape") { done = true; renderSessions(); }
  });
  input.addEventListener("blur", commit);
}

/* ---- user row rendering (bubble + action bar) ---- */

function renderUserRow(row, text, turnIndex, withVersion, images) {
  row.classList.remove("editing");
  row.dataset.prompt = text;
  row.dataset.turnIndex = String(turnIndex);
  row.innerHTML = `
    <div class="msg-col">
      <div class="bubble"></div>
    </div>`;
  const bubble = row.querySelector(".bubble");
  // Accept both shapes: composer snapshots use {name, dataUrl}, replayed
  // messages use {name, url}. Normalize to {name, url} and remember them on
  // the row so re-renders (edit, version switch, cancel) keep the images.
  let imgs = (images || [])
    .filter((img) => img && (img.url || img.dataUrl))
    .map((img) => ({ name: img.name || "", url: img.url || img.dataUrl }));
  if (!imgs.length && images === undefined) {
    try { imgs = JSON.parse(row.dataset.images || "[]"); } catch { imgs = []; }
  }
  if (imgs.length) row.dataset.images = JSON.stringify(imgs);
  else delete row.dataset.images;
  if (imgs.length) {
    const wrap = document.createElement("div");
    wrap.className = "bubble-images";
    for (const img of imgs) {
      const im = document.createElement("img");
      im.src = img.url;
      im.alt = img.name || "attached image";
      im.title = img.name || "";
      wrap.appendChild(im);
    }
    bubble.appendChild(wrap);
  }
  bubble.appendChild(document.createTextNode(fixText(text)));
  const col = row.querySelector(".msg-col");
  const bar = document.createElement("div");
  bar.className = "msg-actions";
  bar.appendChild(addCopyButton(() => fixText(text)));
  const editBtn = iconButton("edit", "Edit prompt");
  editBtn.classList.add("edit-btn");
  editBtn.addEventListener("click", () => startInlineEdit(row));
  bar.appendChild(editBtn);
  col.appendChild(bar);
  if (withVersion) {
    const vc = Number(row.dataset.versionCount || 0);
    if (vc >= 2) renderVersionSwitcher(row, Number(row.dataset.versionIndex || 0), vc);
  }
}

function addUserMessage(text, turnIndex, images) {
  hideEmptyState();
  const row = document.createElement("div");
  row.className = "msg-row user";
  els.messages.appendChild(row);
  renderUserRow(row, text, turnIndex || 0, true, images);
  scrollBottom(true);
  return row;
}

/* Edit affordance: every posted prompt is editable in place; while busy the
   buttons are disabled (backend would 409 anyway). */
function refreshEditAffordance() {
  const rows = els.messages.querySelectorAll(".msg-row.user");
  rows.forEach((row, i) => {
    if (!row.dataset.turnIndex) row.dataset.turnIndex = String(i);
    const editBtn = row.querySelector(".edit-btn");
    if (editBtn) editBtn.disabled = state.busy;
    // Re-render the switcher so boundary + busy disabled states stay correct.
    const vc = Number(row.dataset.versionCount || 0);
    if (vc >= 2) {
      renderVersionSwitcher(row, Number(row.dataset.versionIndex || 0), vc);
    }
  });
}

function addErrorMessage(text) {
  hideEmptyState();
  const row = document.createElement("div");
  row.className = "msg-row assistant";
  row.innerHTML = `
    <div class="avatar"><img src="/static/logo.png" alt=""></div>
    <div class="bubble error"></div>`;
  row.querySelector(".bubble").textContent = fixText(text);
  els.messages.appendChild(row);
  scrollBottom(true);
}

function addStatsLine(stats, tools) {
  if (!stats && !tools) return;
  const bits = [];
  if (stats) {
    if (stats.output_tokens) bits.push(`${stats.output_tokens} out`);
    if (stats.prompt_tokens) bits.push(`${stats.prompt_tokens} in`);
    if (stats.tokens_per_second != null) bits.push(`${Number(stats.tokens_per_second).toFixed(1)} tok/s`);
    if (stats.duration) bits.push(`${Number(stats.duration).toFixed(1)}s`);
    if (stats.steps) bits.push(`${stats.steps} step${stats.steps === 1 ? "" : "s"}`);
  }
  if (tools && tools.calls) {
    bits.push(`${tools.calls} tool call${tools.calls === 1 ? "" : "s"}`);
    if (tools.failed) bits.push(`${tools.failed} failed`);
    if (tools.blocked) bits.push(`${tools.blocked} blocked`);
  }
  if (!bits.length) return;
  const line = document.createElement("div");
  line.className = "stats-line";
  line.textContent = "[stats] " + bits.join(" | ");
  els.messages.appendChild(line);
  scrollBottom();
}

/* ---- row labels ---- */

function fmtDuration(sec) {
  const s = Number(sec);
  if (!isFinite(s) || s <= 0) return "";
  return s >= 10 ? `${Math.round(s)}s` : `${s.toFixed(1)}s`;
}

function rowLabel(name, args) {
  const a = args || {};
  const clip = (v, n) => fixText(String(v ?? "")).slice(0, n);
  switch (name) {
    case "read_file":
      return `Read ${clip(a.path || a.file || "", 70)}`;
    case "write_file":
      return `Wrote ${clip(a.path || "", 70)}`;
    case "edit_file":
      return `Edited ${clip(a.path || "", 70)}`;
    case "search_text":
      return `Searched for ${clip(a.pattern || a.query || "", 60)}`;
    case "search_files":
      return `Found files matching ${clip(a.pattern || "", 60)}`;
    case "list_files":
      return `Listed ${clip(a.directory || ".", 60)}`;
    case "bash":
      return `Ran: ${clip(a.command || "", 60)}`;
    case "web_search":
      return `Searched web for ${clip(a.query || "", 60)}`;
    case "fetch_url":
      return `Fetched ${clip(a.url || "", 70)}`;
    case "update_plan":
      return a.mark_id ? `Updated milestone ${clip(a.mark_id, 20)}` : "Updated plan";
    case "mark_milestone":
      return `Milestone ${clip(a.mark_id || "", 20)} ${clip(a.mark_status || "", 14)}`;
    default:
      return name ? fixText(String(name)) : "tool";
  }
}

/* ------------------------------ activity block ------------------------------ */
/* One collapsible inline section per assistant turn. Inside: a subtle
   vertical timeline of subtask steps; each step groups its thinking,
   intermediate commentary and tool rows. Collapsed by default when done. */

function addActivityBlock(turn) {
  const el = document.createElement("details");
  el.className = "activity";
  el.innerHTML = `
    <summary>
      ${chevronSvg()}
      <span class="activity-dot"></span>
      <span class="activity-label"></span>
    </summary>
    <div class="activity-body">
      <div class="step-list"></div>
    </div>`;
  turn.appendChild(el);
  return el;
}

function activityCounts(actEl) {
  const steps = actEl.querySelectorAll(".step").length;
  const actions = actEl.querySelectorAll(".tool-row").length;
  return { steps, actions };
}

function activitySummaryLabel(actEl, prefix) {
  const { steps, actions } = activityCounts(actEl);
  if (!steps) return "";
  const sLabel = `${steps} step${steps === 1 ? "" : "s"}`;
  if (!actions) return `${prefix || "Worked through"} ${sLabel}`;
  const aLabel = `${actions} action${actions === 1 ? "" : "s"}`;
  return `${prefix || "Completed"} ${sLabel} \u00b7 ${aLabel}`;
}

function updateActivityLabel(actEl, prefix) {
  const label = actEl.querySelector(".activity-label");
  if (label) label.textContent = activitySummaryLabel(actEl, prefix);
}

/* ---- subtask step ---- */

function addStep(actEl, title) {
  const el = document.createElement("details");
  el.className = "step";
  el.innerHTML = `
    <summary>
      ${chevronSvg()}
      <span class="step-dot running"></span>
      <span class="step-title"></span>
      <span class="step-count"></span>
    </summary>
    <div class="step-body">
      <div class="step-think hidden"><pre class="thinking-text"></pre></div>
      <p class="step-note hidden"></p>
      <div class="step-items"></div>
    </div>`;
  el.querySelector(".step-title").textContent = fixText(title || "Working");
  actEl.querySelector(".step-list").appendChild(el);
  return el;
}

function setStepTitle(stepEl, title) {
  if (!title) return;
  const t = stepEl.querySelector(".step-title");
  if (!t) return;
  // Update while the title is still a placeholder or streaming narration
  // (data-streaming="1"), not just when it equals "Working".
  if (t.textContent === "Working" || t.dataset.streaming === "1") {
    t.textContent = fixText(title);
  }
}

/* Mark a step title as streaming narration so later tool hints can replace it. */
function markStepTitleStreaming(stepEl) {
  const t = stepEl && stepEl.querySelector(".step-title");
  if (t) t.dataset.streaming = "1";
}

function appendStepThinking(stepEl, text) {
  if (!stepEl || !text) return;
  const wrap = stepEl.querySelector(".step-think");
  wrap.classList.remove("hidden");
  wrap.querySelector(".thinking-text").textContent += fixText(text);
  scrollBottom();
}

function appendStepNote(stepEl, text) {
  if (!stepEl || !text) return;
  const note = stepEl.querySelector(".step-note");
  note.classList.remove("hidden");
  note.textContent += fixText(text);
  scrollBottom();
}

function setStepNote(stepEl, text) {
  if (!stepEl) return;
  const note = stepEl.querySelector(".step-note");
  if (!text) {
    note.classList.add("hidden");
    note.textContent = "";
    return;
  }
  note.classList.remove("hidden");
  note.textContent = fixText(text);
}

function updateStepCount(stepEl) {
  const n = stepEl.querySelectorAll(".tool-row").length;
  const el = stepEl.querySelector(".step-count");
  el.textContent = n ? `${n} action${n === 1 ? "" : "s"}` : "";
}

function markStepDone(stepEl, failed) {
  const dot = stepEl.querySelector(".step-dot");
  dot.className = "step-dot " + (failed ? "failed" : "ok");
}

/* ---- tool rows (inside a step) ---- */

function addToolRow(stepEl, { id, name, hint, args, status, duration, result, note }) {
  const row = document.createElement("details");
  // Carry the status class on the row itself (not just the dot) so
  // closeLiveStep/finishLiveActivity can detect in-flight tools via
  // ".tool-row.running".
  row.className = "tool-row " + (status || "running");
  row.dataset.toolId = String(id);
  const label = fixText((hint && hint.trim()) || "") || rowLabel(name, args);
  const dur = fmtDuration(duration);
  row.innerHTML = `
    <summary>
      <span class="row-status ${status || "running"}"></span>
      <span class="row-label"></span>
      ${dur ? `<span class="row-dur">${escapeHtml(dur)}</span>` : ""}
      ${chevronSvg()}
    </summary>
    <div class="row-body">
      <div class="row-io-label">Input</div>
      <pre class="row-input"></pre>
      ${note ? `<p class="row-note"></p>` : ""}
      <div class="row-io-label">Output</div>
      <pre class="row-output"></pre>
      <button class="btn btn-ghost row-more hidden" type="button">show more</button>
    </div>`;
  row.querySelector(".row-label").textContent = label;
  row.querySelector(".row-input").textContent = prettyJson(args || {});
  const noteEl = row.querySelector(".row-note");
  if (noteEl) noteEl.textContent = fixText(note || "");
  const outEl = row.querySelector(".row-output");
  const moreBtn = row.querySelector(".row-more");
  const full = fixText(result || "");
  const CLIP = 40; // ~40 lines
  const lines = full.split("\n");
  if (lines.length > CLIP) {
    outEl.textContent = lines.slice(0, CLIP).join("\n");
    outEl.classList.add("clipped");
    moreBtn.classList.remove("hidden");
    moreBtn.addEventListener("click", (e) => {
      e.preventDefault();
      const clipped = outEl.classList.toggle("clipped");
      outEl.textContent = clipped ? lines.slice(0, CLIP).join("\n") : full;
      moreBtn.textContent = clipped ? "show more" : "show less";
    });
  } else {
    outEl.textContent = full;
  }
  stepEl.querySelector(".step-items").appendChild(row);
  updateStepCount(stepEl);
  return row;
}

function setRowStatus(row, status, result, duration) {
  row.classList.remove("running", "ok", "failed", "blocked", "stopped");
  row.classList.add(status);
  const dot = row.querySelector(".row-status");
  dot.className = `row-status ${status}`;
  dot.title = STATUS_LABEL[status] || status;
  const label = row.querySelector(".row-label");
  if (status === "blocked") label.textContent += " \u00b7 blocked";
  else if (status === "failed") label.textContent += " \u00b7 failed";
  else if (status === "stopped") label.textContent += " \u00b7 stopped";
  if (duration != null && !row.querySelector(".row-dur")) {
    const dur = fmtDuration(duration);
    if (dur) {
      const span = document.createElement("span");
      span.className = "row-dur";
      span.textContent = dur;
      row.querySelector("summary").insertBefore(span, row.querySelector(".chev"));
    }
  }
  if (result) {
    const outEl = row.querySelector(".row-output");
    const full = fixText(result);
    const CLIP = 40;
    const lines = full.split("\n");
    const moreBtn = row.querySelector(".row-more");
    if (lines.length > CLIP) {
      outEl.textContent = lines.slice(0, CLIP).join("\n");
      outEl.classList.add("clipped");
      moreBtn.classList.remove("hidden");
      moreBtn.addEventListener("click", (e) => {
        e.preventDefault();
        const clipped = outEl.classList.toggle("clipped");
        outEl.textContent = clipped ? lines.slice(0, CLIP).join("\n") : full;
        moreBtn.textContent = clipped ? "show more" : "show less";
      });
    } else {
      outEl.textContent = full;
    }
  }
}

/* ---- final answer text block ---- */

/* Small Copy button on every fenced code block inside a rendered answer. */
function addCodeCopyButtons(bubble) {
  for (const pre of bubble.querySelectorAll("pre")) {
    if (pre.querySelector(".code-copy")) continue;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "code-copy";
    btn.title = "Copy code";
    btn.innerHTML = `${iconSvg("copy")}<span>Copy</span>`;
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      const code = pre.querySelector("code");
      const text = fixText((code || pre).textContent || "");
      const ok = await copyToClipboard(text);
      btn.classList.toggle("copied", ok);
      const span = btn.querySelector("span");
      if (span) span.textContent = ok ? "Copied" : "Failed";
      setTimeout(() => {
        btn.classList.remove("copied");
        if (span) span.textContent = "Copy";
      }, 1500);
    });
    pre.appendChild(btn);
  }
}

function addTextBlock(turn, content) {
  const el = document.createElement("div");
  el.className = "text-block";
  el.innerHTML = `<div class="bubble">${renderMarkdown(fixText(content))}</div>`;
  el._raw = content || "";
  turn.appendChild(el);
  addCodeCopyButtons(el.querySelector(".bubble"));
  el.appendChild(addCopyButton(() => fixText(el._raw || ""), "Copy response"));
  return el;
}

function setTextBlockContent(el, content) {
  el._raw = content || "";
  const bubble = el.querySelector(".bubble");
  bubble.innerHTML = renderMarkdown(fixText(content));
  addCodeCopyButtons(bubble);
  scrollBottom();
}

/* ------------------------------ live turn builder ------------------------------ */

const live = {
  row: null,
  turn: null,
  activity: null, // collapsible activity block for this turn
  step: null, // current subtask step element
  text: null, // final answer text block (created on done)
  raw: "", // accumulated streamed narration (whole turn)
  stepRaw: "", // narration accumulated for the CURRENT step only
  hasToolsInStep: false, // did the current step run any tool?
  hintSource: "default", // "default" | "reasoning" | "token" | "tool" | "plan"
  rows: new Map(), // tool id -> row element
  steps: 0,
  actions: 0,
  hint: "", // current live status hint (primary text on the top bar)
  t0: 0, // turn start timestamp for the live elapsed counter
  elapsedTimer: null,
};

/* Live elapsed seconds (e.g. "4.2s") in the activity bar while running. */
function startElapsedTimer() {
  stopElapsedTimer();
  live.t0 = Date.now();
  live.elapsedTimer = setInterval(() => {
    const el = live.activity && live.activity.querySelector(".activity-elapsed");
    if (el) el.textContent = ((Date.now() - live.t0) / 1000).toFixed(1) + "s";
  }, 100);
}

function stopElapsedTimer() {
  if (live.elapsedTimer) { clearInterval(live.elapsedTimer); live.elapsedTimer = null; }
}

function ensureLiveTurn() {
  if (live.turn) return;
  hideEmptyState();
  live.row = document.createElement("div");
  live.row.className = "msg-row assistant";
  live.row.innerHTML = `<div class="avatar"><img src="/static/logo.png" alt=""></div><div class="turn-blocks"></div>`;
  els.messages.appendChild(live.row);
  live.turn = live.row.querySelector(".turn-blocks");
}

function ensureLiveActivity() {
  ensureLiveTurn();
  if (!live.activity) {
    live.activity = addActivityBlock(live.turn);
    live.activity.classList.add("running");
    // Keep the activity block OPEN while the turn runs so thinking tokens,
    // step hints and tool rows are visible as they stream. It collapses
    // again in finishLiveActivity().
    live.activity.open = true;
  }
  return live.activity;
}

function ensureLiveStep(title) {
  ensureLiveActivity();
  if (!live.step) {
    live.step = addStep(live.activity, title || "Working");
    // Open the current step so its thinking/note/tools stream into view.
    live.step.open = true;
    live.steps += 1;
    live.stepRaw = "";
    live.hasToolsInStep = false;
    live.hintSource = "default";
  } else if (title) {
    setStepTitle(live.step, title);
  }
  return live.step;
}

/* Close the current step (mark dot done if nothing still running) and reset
   per-step state so the next step_start begins a fresh subtask. */
function closeLiveStep() {
  if (!live.step) return;
  const hasRunning = !!live.step.querySelector(".tool-row.running");
  const hasContent = live.hasToolsInStep || live.stepRaw.trim() ||
    !live.step.querySelector(".step-think").classList.contains("hidden");
  if (!hasRunning && hasContent) markStepDone(live.step, false);
  // Collapse finished steps; only the CURRENT step stays open while running.
  live.step.open = false;
  // Drop steps that never got any content (e.g. the placeholder step created
  // on send before the first step_start) so no empty husks pile up.
  if (!hasContent && !hasRunning) live.step.remove();
  live.step = null;
  live.stepRaw = "";
  live.hasToolsInStep = false;
  live.hintSource = "default";
}

/* The live status hint is the PRIMARY prominent text on the top bar.
   Step/action counts are deliberately NOT shown while running -- they only
   matter after the turn finishes (the collapsed activity summary carries
   "Completed N steps Â· N actions"). Only the elapsed timer stays live. */
function updateLiveBar() {
  if (!live.activity) return;
  const label = live.activity.querySelector(".activity-label");
  if (!label) return;
  label.innerHTML = "";
  const hint = document.createElement("span");
  hint.className = "activity-hint";
  hint.textContent = live.hint || "Thinking\u2026";
  const elapsed = document.createElement("span");
  elapsed.className = "activity-elapsed";
  elapsed.textContent = live.t0 ? ((Date.now() - live.t0) / 1000).toFixed(1) + "s" : "0.0s";
  label.appendChild(hint);
  label.appendChild(elapsed);
}

/* Update the live status hint shown in the activity bar + status pill.
   source: "default" | "reasoning" | "token" | "tool" | "plan" -- a source can
   only be overridden by an equal-or-later priority source. */
const HINT_PRIORITY = { default: 0, reasoning: 1, token: 2, plan: 2, tool: 3 };

function setLiveHint(hint, source) {
  const src = source || "token";
  if (HINT_PRIORITY[src] < HINT_PRIORITY[live.hintSource]) return;
  const clean = fixText((hint || "").trim());
  if (!clean) return;
  live.hint = clean;
  live.hintSource = src;
  updateLiveBar();
  setStatus("Running: " + clean);
}

/* Extract a clean single-line hint from streamed narration: strip markdown
   syntax, take the first sentence/line, cap at ~90 chars. */
function narrationHint(text) {
  let t = fixText(text || "").trim();
  if (!t) return "";
  t = t.split("\n")[0]
    .replace(/^#{1,6}\s*/, "")            // heading markers
    .replace(/^[*+-]\s+/, "")             // list bullets
    .replace(/^\d+\.\s*/, "")             // ordered list
    .replace(/[*_`>#]/g, "")              // inline markdown chars
    .replace(/\[([^\]]*)\]\([^)]*\)/g, "$1") // links -> text
    .trim();
  const sentence = t.split(/(?<=[.!?])\s/)[0] || t;
  const out = sentence.length > 90 ? sentence.slice(0, 90).trimEnd() + "\u2026" : sentence;
  return out;
}

function resetLiveTurn() {
  live.row = null;
  live.turn = null;
  live.activity = null;
  live.step = null;
  live.text = null;
  live.raw = "";
  live.stepRaw = "";
  live.hasToolsInStep = false;
  live.hintSource = "default";
  live.rows.clear();
  live.steps = 0;
  live.actions = 0;
  live.hint = "";
  stopElapsedTimer();
  live.t0 = 0;
}

/* Create the live turn + activity bar IMMEDIATELY on send, with a pulsing
   dot and initial "Thinking\u2026" hint -- zero blank gap before the first
   model token or tool call. */
function startLiveTurn() {
  planState.dismissed = false; // a new turn may show the plan again
  ensureLiveActivity();
  ensureLiveStep();
  setLiveHint("Thinking\u2026", "default");
  updateLiveBar();
  setStatus("Thinking\u2026");
  startElapsedTimer();
}

/* Collapse the activity block and set its final summary label. */
function finishLiveActivity(prefix) {
  if (!live.activity) return;
  stopElapsedTimer();
  live.activity.classList.remove("running");
  live.activity.open = false; // collapsed when finished (was open while streaming)
  updateActivityLabel(live.activity, prefix);
  // Mark any still-running steps/rows as stopped.
  for (const step of live.activity.querySelectorAll(".step")) {
    const dot = step.querySelector(".step-dot");
    if (dot.classList.contains("running")) dot.className = "step-dot stopped";
  }
  for (const row of live.activity.querySelectorAll(".tool-row.running")) {
    setRowStatus(row, "stopped", "", null);
  }
}

function handleLiveEvent(ev) {
  switch (ev.type) {
    case "step_start": {
      // Advance to a fresh subtask: close the previous step (if it had any
      // content) and reset per-step state so tools never pile into Step 1.
      closeLiveStep();
      const step = ensureLiveStep();
      // Fresh phase hint: the user immediately sees the agent moved on
      // instead of a stale previous tool label.
      setLiveHint(live.actions > 0 ? "Analyzing results\u2026" : "Thinking\u2026", "default");
      updateLiveBar();
      setStatus("working");
      break;
    }
    case "reasoning": {
      const step = ensureLiveStep();
      appendStepThinking(step, ev.text || "");
      // Keep the top hint on "Thinking\u2026" while reasoning (only if no
      // more specific tool/plan hint is active).
      if (live.hintSource === "default" || live.hintSource === "reasoning") {
        setLiveHint("Thinking\u2026", "reasoning");
      }
      break;
    }
    case "token": {
      const step = ensureLiveStep();
      live.raw += ev.text || "";
      live.stepRaw += ev.text || "";
      appendStepNote(step, ev.text || "");
      // Continuously update the top hint from the CURRENT step's narration
      // (no first-token freeze): markdown-stripped first sentence, ~90 chars.
      if (live.hintSource !== "tool") {
        const hint = narrationHint(live.stepRaw);
        if (hint) {
          setLiveHint(hint, "token");
          markStepTitleStreaming(step);
          setStepTitle(step, hint);
        }
      }
      break;
    }
    case "tool_start": {
      const step = ensureLiveStep();
      const row = addToolRow(step, {
        id: ev.id, name: ev.name, hint: ev.hint, args: ev.args,
        status: "running", result: "", note: "",
      });
      live.rows.set(String(ev.id), row);
      live.actions += 1;
      live.hasToolsInStep = true;
      // Tool hint is the most specific source: it overrides narration/plan.
      const hint = (ev.hint && ev.hint.trim()) || rowLabel(ev.name, ev.args);
      setLiveHint(hint, "tool");
      setStepTitle(step, hint);
      updateLiveBar();
      break;
    }
    case "tool_end": {
      const row = live.rows.get(String(ev.id));
      if (row) {
        let status = ev.status || "ok";
        if (status === "ok" && (ev.result || "").startsWith(BLOCKED_PREFIX)) status = "blocked";
        setRowStatus(row, status, ev.result, ev.duration);
        const step = row.closest(".step");
        if (step) markStepDone(step, status === "failed" || status === "blocked");
      }
      break;
    }
    case "step_end": {
      // Mark the current step's dot done if no tools are still running.
      if (live.step && !live.step.querySelector(".tool-row.running")) {
        markStepDone(live.step, false);
      }
      break;
    }
    case "plan": {
      renderPlan(ev);
      // Surface the active milestone as the top hint when no more specific
      // tool hint is active.
      const active = (ev.milestones || []).find((m) => m.status === "in_progress");
      if (active && live.hintSource !== "tool") {
        setLiveHint(fixText(active.text || active.id || ""), "plan");
      }
      break;
    }
    case "session_title": {
      const t = fixText(ev.title || "");
      if (t) {
        for (const s of state.sessions) {
          if (!ev.sid || s.sid === ev.sid) s.title = t;
        }
        renderSessions();
        if (!ev.sid || ev.sid === state.activeSid) els.chatTitle.textContent = t;
      }
      break;
    }
    case "heartbeat":
      break;
    case "done": {
      const answer = ev.answer || "";
      // Drop the streamed narration from the last step to avoid duplicating
      // the final answer inside the step note.
      if (live.step) setStepNote(live.step, "");
      // Drop an empty final thinking-only step (no thinking, no tools, no note).
      if (live.step) {
        const thinkVisible = !live.step.querySelector(".step-think").classList.contains("hidden");
        const hasTools = live.step.querySelectorAll(".tool-row").length > 0;
        if (!thinkVisible && !hasTools) live.step.remove();
      }
      if (answer) {
        ensureLiveTurn();
        if (live.text) setTextBlockContent(live.text, answer);
        else live.text = addTextBlock(live.turn, answer);
      } else if (live.raw.trim()) {
        // No explicit answer: keep the streamed narration as the response.
        ensureLiveTurn();
        live.text = addTextBlock(live.turn, live.raw);
      }
      finishLiveActivity("Completed");
      closePlanPanel(); // never leave the planning window open after a turn
      addStatsLine(ev.stats, ev.tools);
      if (ev.session && ev.session !== state.activeSid) state.activeSid = ev.session;
      syncChatTitle();
      if (ev.turn_index != null && (ev.version_count || 0) > 0) {
        const row = els.messages.querySelector(
          `.msg-row.user[data-turn-index="${ev.turn_index}"]`);
        if (row) {
          row.dataset.versionCount = String(ev.version_count);
          row.dataset.versionIndex = String(ev.version_index || 0);
          renderVersionSwitcher(row, ev.version_index || 0, ev.version_count);
        }
      }
      refreshSessions();
      refreshEditAffordance();
      break;
    }
    case "cancelled":
      finishLiveActivity("Stopped after");
      closePlanPanel();
      if (live.raw.trim() && !live.text) {
        ensureLiveTurn();
        live.text = addTextBlock(live.turn, live.raw);
        if (live.step) setStepNote(live.step, "");
      }
      break;
    case "note": {
      // Informational system note (e.g. "routed to the vision model").
      ensureLiveTurn();
      const noteEl = document.createElement("div");
      noteEl.className = "vision-note";
      noteEl.textContent = ev.text || "";
      live.turn.appendChild(noteEl);
      scrollBottom();
      break;
    }
    case "error":
      finishLiveActivity("Stopped after");
      closePlanPanel();
      ensureLiveTurn();
      addErrorMessage(ev.message || "Unknown error");
      break;
  }
}

function setStatus(text) {
  els.statusPill.innerHTML = '<span class="dot"></span> ';
  els.statusPill.appendChild(document.createTextNode(text || "working"));
}

/* ------------------------------ replay rendering ------------------------------ */

function renderReplayMessage(msg) {
  hideEmptyState();
  if (msg.role === "user") {
    addUserMessage(msg.content, msg.turn_index || 0, msg.image_urls);
    if (msg.version_count >= 2) {
      const rows = els.messages.querySelectorAll(".msg-row.user");
      const row = rows[rows.length - 1];
      if (row) {
        row.dataset.versionCount = String(msg.version_count);
        row.dataset.versionIndex = String(msg.version_index || 0);
        renderVersionSwitcher(row, msg.version_index || 0, msg.version_count);
      }
    }
    return;
  }
  if (msg.role !== "turn") return;
  const row = document.createElement("div");
  row.className = "msg-row assistant";
  row.innerHTML = `<div class="avatar"><img src="/static/logo.png" alt=""></div><div class="turn-blocks"></div>`;
  els.messages.appendChild(row);
  const turn = row.querySelector(".turn-blocks");

  const steps = Array.isArray(msg.steps) ? msg.steps : [];
  if (steps.length) {
    const act = addActivityBlock(turn); // collapsed by default
    for (const step of steps) {
      const stepEl = addStep(act, step.title || "Working");
      if (step.thinking) {
        const wrap = stepEl.querySelector(".step-think");
        wrap.classList.remove("hidden");
        wrap.querySelector(".thinking-text").textContent = fixText(step.thinking);
      }
      if (step.note) setStepNote(stepEl, step.note);
      const failed = (step.items || []).some(
        (it) => it.status === "failed" || it.status === "blocked"
      );
      for (const item of step.items || []) {
        addToolRow(stepEl, {
          id: item.id || Math.random(),
          name: item.name, hint: item.hint, args: item.args,
          status: item.status || "ok", duration: item.duration,
          result: item.result || "", note: "",
        });
      }
      markStepDone(stepEl, failed);
    }
    updateActivityLabel(act, "Completed");
  }
  if (msg.answer) addTextBlock(turn, msg.answer);
}

/* ------------------------------ plan panel (structured state, not parsed text) ------------------------------ */

/* Display-only status resilience: some models write "(DONE" / "[DONE]" /
   "[x]" into milestone text instead of calling mark_milestone. Show those
   as completed WITHOUT mutating state.json. */
function planDisplayStatus(m) {
  const status = (m && m.status) || "pending";
  if (status === "completed") return "completed";
  const t = String((m && m.text) || "").trim();
  if (/^\[x\]/i.test(t) || /\(DONE/i.test(t) || /\[DONE\]/i.test(t)) return "completed";
  return status;
}

/* Crisp inline SVG status icons (12x12, stroke 2.2). */
function planStatusSvg(status) {
  const paths = {
    completed: '<polyline points="20 6 9 17 4 12"></polyline>',
    in_progress: '<circle cx="12" cy="12" r="6" fill="currentColor" stroke="none"></circle>',
    blocked: '<line x1="10" y1="15" x2="10" y2="9"></line><line x1="14" y1="15" x2="14" y2="9"></line>',
    failed: '<line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line>',
    pending: '<circle cx="12" cy="12" r="7"></circle>',
  };
  return `<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths[status] || paths.pending}</svg>`;
}

/* Free-form fallback: parse bullet/numbered lines from ev.plan text when the
   backend sent no structured milestones, so an active plan is never hidden. */
function planFreeformItems(planText) {
  const items = [];
  for (const raw of String(planText || "").split("\n")) {
    const line = raw.trim();
    const m = line.match(/^(?:[-*\u2022]|\d+[.)])\s+(.*)$/);
    if (m && m[1].trim()) {
      items.push({ id: "", text: m[1].trim(), status: "pending", evidence: "" });
    }
  }
  return items;
}

/* Last rendered snapshot + manual dismiss/collapse state (per turn). */
const planState = { milestones: [], plan: "", dismissed: false, userCollapsed: false };

/* Cleanly hide the plan panel and reset its content. A manual dismiss
   (planState.dismissed) persists for the rest of the turn -- it is only
   cleared when a new turn starts (startLiveTurn). */
function closePlanPanel() {
  els.planPanel.classList.add("hidden");
  els.planPanel.innerHTML = "";
  planState.milestones = [];
  planState.plan = "";
  planState.userCollapsed = false;
}

function renderPlan(ev) {
  const evMilestones = (ev && ev.milestones) || [];
  const planText = fixText((ev && ev.plan) || "");
  let milestones = evMilestones;
  if (!milestones.length && planText.trim()) {
    milestones = planFreeformItems(planText);
  }
  if (!milestones.length) { closePlanPanel(); return; }
  planState.milestones = milestones;
  planState.plan = planText;
  if (planState.dismissed) return; // user closed it manually this turn

  const total = milestones.length;
  const done = milestones.filter((m) => planDisplayStatus(m) === "completed").length;
  const pct = total ? Math.round((done / total) * 100) : 0;
  const active = milestones.find((m) => planDisplayStatus(m) === "in_progress");
  const activePreview = active ? fixText(active.text || active.id || "") : "";
  const allDone = total > 0 && done === total;

  const rows = milestones.map((m) => {
    const status = planDisplayStatus(m);
    const text = fixText(m.text || m.id || "");
    const evidence = fixText(m.evidence || "");
    const title = evidence ? ` title="${escapeHtml(evidence)}"` : "";
    return `<div class="plan-item ${escapeHtml(status)}"><span class="plan-icon">${planStatusSvg(status)}</span><span class="plan-text"${title}>${escapeHtml(text)}</span></div>`;
  }).join("");

  const openAttr = planState.userCollapsed ? "" : " open";
  els.planPanel.classList.remove("hidden");
  els.planPanel.innerHTML = `
    <details class="plan-card"${openAttr}>
      <summary class="plan-head">
        <span class="plan-chev">${chevronSvg()}</span>
        <span class="plan-title">Plan</span>
        <span class="plan-progress-pill">${done} / ${total}</span>
        <span class="plan-active-preview">${escapeHtml(activePreview)}</span>
        <button type="button" class="plan-close" aria-label="Close plan" title="Close plan">&times;</button>
      </summary>
      <div class="plan-bar"><div class="plan-bar-fill" style="width:${pct}%"></div></div>
      <div class="plan-list">${rows}</div>
    </details>`;

  const card = els.planPanel.querySelector(".plan-card");
  if (card) {
    // Preserve a manual collapse across incoming plan updates this turn.
    card.addEventListener("toggle", () => {
      planState.userCollapsed = !card.open;
    });
    // All milestones completed mid-turn: collapse cleanly; the panel itself
    // is hidden when the turn finishes (done/cancelled/error).
    if (allDone) card.open = false;
  }
  const closeBtn = els.planPanel.querySelector(".plan-close");
  if (closeBtn) {
    closeBtn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      planState.dismissed = true;
      closePlanPanel();
    });
  }
}

/* ------------------------------ SSE chat + Stop ------------------------------ */

/* The send button carries both an Arrow-Up and a Stop-Square SVG; CSS
   (.stop-mode) morphs between them, so setBusy only toggles the class. */
function setBusy(busy) {
  state.busy = busy;
  syncSendButton();
  els.statusPill.classList.toggle("hidden", !busy);
  if (busy) startTelemetryPoll(); else stopTelemetryPoll();
  refreshTelemetry(); // immediate snapshot on both edges
  if (!busy) els.input.focus();
}

/* --------------------- context ring + tok/s telemetry --------------------- */

function fmtTokens(n) {
  if (n == null) return "\u2014";
  if (n >= 1000) return (n / 1000).toFixed(n >= 10000 ? 0 : 1) + "k";
  return String(Math.round(n));
}

function renderTelemetry(t) {
  if (!els.ctxRing) return;
  const used = t.context_tokens, total = t.context_total;
  const frac = (used != null && total) ? Math.min(1, used / total) : 0;
  // r=15.9155 => circumference 100, so dashoffset maps directly to percent.
  els.ctxRingFg.setAttribute("stroke-dashoffset", String(100 - frac * 100));

  // Colour by the REAL context-management phases, not arbitrary percentages:
  //   green  = below the masking clear_target (safe, no cleanup yet)
  //   yellow = masking zone (clear_target .. trigger): bulky tool payloads get masked
  //   red    = above trigger: masking + summarization/compaction is kicking in
  // Fall back to window fractions only if the backend didn't send thresholds.
  const clearTarget = t.clear_target, trigger = t.trigger;
  let phase, phaseLabel;
  if (used == null || (clearTarget == null && trigger == null)) {
    phase = frac >= 0.9 ? "danger" : (frac >= 0.7 ? "warn" : "ok");
    phaseLabel = frac >= 0.9 ? "near limit" : (frac >= 0.7 ? "filling" : "healthy");
  } else if (trigger != null && used > trigger) {
    phase = "danger"; phaseLabel = "summarizing";
  } else if (clearTarget != null && used > clearTarget) {
    phase = "warn"; phaseLabel = "masking";
  } else {
    phase = "ok"; phaseLabel = "healthy";
  }
  els.ctxRing.classList.toggle("ok", phase === "ok");
  els.ctxRing.classList.toggle("warn", phase === "warn");
  els.ctxRing.classList.toggle("danger", phase === "danger");

  // Center label: percent used (always visible, even at 0%).
  els.ctxRingTok.textContent = (used != null && total) ? `${Math.round(frac * 100)}%` : "\u2014";
  const rows = [];
  rows.push(`<div class="tip-row"><span class="tip-label">Context</span><span class="tip-val">${used != null ? fmtTokens(used) : "\u2014"} / ${total ? fmtTokens(total) : "\u2014"}</span></div>`);
  rows.push(`<div class="tip-row"><span class="tip-label">Used</span><span class="tip-val">${(used != null && total) ? Math.round(frac * 100) + "%" : "\u2014"}</span></div>`);
  rows.push(`<div class="tip-row"><span class="tip-label">Phase</span><span class="tip-val tip-phase ${phase}">${phaseLabel}</span></div>`);
  if (clearTarget != null && trigger != null) {
    rows.push(`<div class="tip-row"><span class="tip-label">Masking</span><span class="tip-val">&gt; ${fmtTokens(clearTarget)}</span></div>`);
    rows.push(`<div class="tip-row"><span class="tip-label">Summarize</span><span class="tip-val">&gt; ${fmtTokens(trigger)}</span></div>`);
  }
  rows.push(`<div class="tip-row"><span class="tip-label">Speed</span><span class="tip-val">${t.tokens_per_second != null ? Number(t.tokens_per_second).toFixed(1) + " tok/s" : "\u2014"}</span></div>`);
  els.ctxRingTip.innerHTML = rows.join("");
  els.ctxRing.setAttribute("aria-label",
    `Context usage ${used != null ? fmtTokens(used) : "unknown"} of ${total ? fmtTokens(total) : "unknown"} tokens (${phaseLabel})`);
}

let telemetryTimer = null;
async function refreshTelemetry() {
  try {
    const resp = await fetch("/api/telemetry");
    if (resp.ok) renderTelemetry(await resp.json());
  } catch { /* keep last snapshot */ }
}
function startTelemetryPoll() {
  stopTelemetryPoll();
  refreshTelemetry();
  telemetryTimer = setInterval(refreshTelemetry, 1000);
}
function stopTelemetryPoll() {
  if (telemetryTimer) { clearInterval(telemetryTimer); telemetryTimer = null; }
}

/* Single source of truth for the send/stop button state + color coding. */
/* ------------------------------ image attachments ------------------------------ */

const MAX_ATTACH = 4; // mirrors backend max_images_per_message default

/* When the server's Python lacks Pillow, image attachments would crash the
   agent mid-turn. Hide the attach affordances so users can't stage images. */
function applyImageSupport(enabled) {
  if (enabled) return;
  state.pendingImages = [];
  renderAttachStrip();
  if (els.btnAttach) {
    els.btnAttach.classList.add("hidden");
    els.btnAttach.disabled = true;
    els.btnAttach.title = "Image attachments unavailable: Pillow is not installed on the server";
  }
  if (els.fileInput) els.fileInput.disabled = true;
  if (dropOverlay) dropOverlay.style.display = "none";
  window.__imageSupport = false;
}

function addFilesToComposer(fileList) {
  if (window.__imageSupport === false) return;
  const files = Array.from(fileList || []).filter((f) => f.type.startsWith("image/"));
  if (!files.length) return;
  for (const file of files) {
    if (state.pendingImages.length >= MAX_ATTACH) break;
    const reader = new FileReader();
    reader.onload = () => {
      state.pendingImages.push({ name: file.name || "image", dataUrl: String(reader.result) });
      renderAttachStrip();
      syncSendButton();
    };
    reader.readAsDataURL(file);
  }
}

function renderAttachStrip() {
  const strip = els.attachStrip;
  strip.innerHTML = "";
  state.pendingImages.forEach((img, i) => {
    const thumb = document.createElement("div");
    thumb.className = "attach-thumb";
    thumb.title = img.name;
    const im = document.createElement("img");
    im.src = img.dataUrl;
    im.alt = img.name;
    thumb.appendChild(im);
    const name = document.createElement("div");
    name.className = "attach-name";
    name.textContent = img.name;
    thumb.appendChild(name);
    const rm = document.createElement("button");
    rm.type = "button";
    rm.className = "attach-remove";
    rm.textContent = "\u00d7";
    rm.title = "Remove image";
    rm.addEventListener("click", () => {
      state.pendingImages.splice(i, 1);
      renderAttachStrip();
      syncSendButton();
    });
    thumb.appendChild(rm);
    strip.appendChild(thumb);
  });
  strip.classList.toggle("hidden", state.pendingImages.length === 0);
}

function clearPendingImages() {
  state.pendingImages = [];
  renderAttachStrip();
}

els.btnAttach.addEventListener("click", () => els.fileInput.click());
els.fileInput.addEventListener("change", () => {
  addFilesToComposer(els.fileInput.files);
  els.fileInput.value = ""; // allow re-picking the same file
});

/* ---- drag-and-drop anywhere on the portal (ChatGPT-style overlay) ---- */

const dropOverlay = document.createElement("div");
dropOverlay.className = "drop-overlay hidden";
dropOverlay.innerHTML = `<div class="drop-overlay-box">Drop images to attach<small>PNG, JPG, GIF or WebP &middot; up to ${MAX_ATTACH} images</small></div>`;
document.body.appendChild(dropOverlay);

let dragDepth = 0;
function hasImageFiles(e) {
  const items = e.dataTransfer && e.dataTransfer.items;
  if (items) {
    for (const it of items) {
      if (it.kind === "file" && (it.type || "").startsWith("image/")) return true;
    }
  }
  return false;
}
window.addEventListener("dragenter", (e) => {
  if (!hasImageFiles(e)) return;
  e.preventDefault();
  dragDepth += 1;
  dropOverlay.classList.remove("hidden");
});
window.addEventListener("dragover", (e) => {
  if (dropOverlay.classList.contains("hidden")) return;
  e.preventDefault(); // required so "drop" fires
});
window.addEventListener("dragleave", (e) => {
  e.preventDefault();
  dragDepth = Math.max(0, dragDepth - 1);
  if (dragDepth === 0) dropOverlay.classList.add("hidden");
});
window.addEventListener("drop", (e) => {
  e.preventDefault();
  dragDepth = 0;
  dropOverlay.classList.add("hidden");
  if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) {
    addFilesToComposer(e.dataTransfer.files);
  }
});

/* ---- paste images straight from the clipboard ---- */

document.addEventListener("paste", (e) => {
  if (!e.clipboardData) return;
  const files = Array.from(e.clipboardData.files || []).filter((f) => f.type.startsWith("image/"));
  if (files.length) {
    e.preventDefault();
    addFilesToComposer(files);
  }
});

function syncSendButton() {
  const hasText = !!(els.input.value || "").trim() || state.pendingImages.length > 0;
  if (state.busy) {
    // Live generation: unmistakable crimson Stop button, immediately clickable.
    els.send.disabled = false;
    els.send.classList.add("stop-mode");
    els.send.setAttribute("aria-label", "Stop generation");
    els.send.title = "Stop generation";
  } else {
    els.send.classList.remove("stop-mode");
    els.send.setAttribute("aria-label", "Send");
    els.send.title = "Send";
    // Idle: Send is enabled only when there is text; empty box = muted pill.
    els.send.disabled = !hasText;
  }
}

async function stopGeneration() {
  // Brief visual feedback so repeated clicks don't stack.
  els.send.disabled = true;
  try {
    await fetch("/api/chat/stop", { method: "POST" });
  } catch { /* abort below still cleans up the UI */ }
  if (state.controller) state.controller.abort();
}

async function sendMessage(text) {
  if (state.busy || (!text.trim() && !state.pendingImages.length)) return;
  // Snapshot staged attachments, then clear the strip immediately.
  const images = state.pendingImages.map((img) => ({ name: img.name, dataUrl: img.dataUrl }));
  clearPendingImages();
  addUserMessage(text, 0, images);
  els.input.value = "";
  autosize();
  syncSendButton();
  setBusy(true);
  resetLiveTurn();
  startLiveTurn(); // immediate activity bar + initial hint -- zero blank gap

  try {
    const controller = new AbortController();
    state.controller = controller;
    const payload = JSON.stringify({
      message: text,
      ...(images.length ? { images: images.map((img) => ({ name: img.name, data_base64: img.dataUrl })) } : {}),
    });
    let resp = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: payload,
      signal: controller.signal,
    });
    if (resp.status === 409) {
      // Just-stopped turn: the backend is still releasing the old worker.
      // Retry briefly instead of dead-ending with "agent is busy".
      for (let i = 0; i < 10 && resp.status === 409; i++) {
        await new Promise((r) => setTimeout(r, 500));
        resp = await fetch("/api/chat", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: payload,
          signal: controller.signal,
        });
      }
    }
    if (!resp.ok) {
      let detail = `HTTP ${resp.status}`;
      try { detail = (await resp.json()).detail || detail; } catch { /* ignore */ }
      throw new Error(detail);
    }

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let idx;
      while ((idx = buffer.indexOf("\n\n")) !== -1) {
        const chunk = buffer.slice(0, idx);
        buffer = buffer.slice(idx + 2);
        for (const line of chunk.split("\n")) {
          if (!line.startsWith("data: ")) continue;
          let event;
          try { event = JSON.parse(line.slice(6)); } catch { continue; }
          handleLiveEvent(event);
        }
      }
    }
  } catch (err) {
    if (err.name === "AbortError") {
      // User pressed Stop: keep partial turn on screen, mark it stopped.
      finishLiveActivity("Stopped after");
    } else {
      addErrorMessage(String(err.message || err));
    }
  } finally {
    state.controller = null;
    setBusy(false);
    refreshEditAffordance();
    scrollBottom(true);
  }
}

/* ------------------------------ sessions sidebar ------------------------------ */

/* Resolve a display title for a session: real title, then preview, then a
   short "Chat <id>" fallback. Used everywhere #chat-title is set. */
function sessionDisplayTitle(sess, fallbackSid) {
  const t = fixText((sess && sess.title) || "") || fixText((sess && sess.preview) || "");
  if (t) return t.length > 60 ? t.slice(0, 57) + "\u2026" : t;
  if (fallbackSid) return `Chat \u00b7 ${String(fallbackSid).slice(-9)}`;
  return "New chat";
}

/* Keep the topbar title in sync with the active session. */
function syncChatTitle() {
  const sess = state.sessions.find((s) => s.sid === state.activeSid);
  els.chatTitle.textContent = sessionDisplayTitle(sess, state.activeSid);
}

function dayLabel(iso) {
  const d = new Date(iso);
  if (isNaN(d)) return "Earlier";
  const today = new Date();
  const yest = new Date();
  yest.setDate(today.getDate() - 1);
  const same = (a, b) => a.toDateString() === b.toDateString();
  if (same(d, today)) return "Today";
  if (same(d, yest)) return "Yesterday";
  const weekAgo = new Date();
  weekAgo.setDate(today.getDate() - 7);
  if (d >= weekAgo) {
    return d.toLocaleDateString(undefined, { weekday: "long" });
  }
  return d.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
}

async function refreshSessions() {
  try {
    const resp = await fetch("/api/sessions");
    const data = await resp.json();
    state.sessions = data.sessions || [];
    state.activeSid = data.active || state.activeSid;
    renderSessions();
    syncChatTitle();
  } catch { /* offline: keep last list */ }
}

function renderSessions() {
  els.sessionList.innerHTML = "";
  // Live filter from the inline chat search (title match, case-insensitive).
  const q = (els.chatSearch && !els.chatSearchWrap.classList.contains("hidden")
    ? els.chatSearch.value : "").trim().toLowerCase();
  let currentDay = null;
  for (const s of state.sessions) {
    const title = fixText(s.title) || fixText(s.preview) || "Untitled session";
    if (q && !title.toLowerCase().includes(q)) continue;
    const label = dayLabel(s.started);
    if (label !== currentDay) {
      currentDay = label;
      const head = document.createElement("div");
      head.className = "session-day";
      head.textContent = label;
      els.sessionList.appendChild(head);
    }
    const item = document.createElement("div");
    item.className = "session-item" + (s.sid === state.activeSid ? " active" : "");
    item.tabIndex = 0;
    item.innerHTML = `
      <div class="session-title"></div>
      <div class="session-actions">
        <button class="session-act session-rename" type="button" title="Rename session"></button>
        <button class="session-act session-del" type="button" title="Delete session"></button>
      </div>`;
    const titleEl = item.querySelector(".session-title");
    titleEl.textContent = title;
    // Metadata lives in the native tooltip so the row stays single-line.
    const when = new Date(s.started);
    const time = isNaN(when) ? "" : when.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
    const meta = [time, `${s.messages} msg`, s.model].filter(Boolean).join(" \u00b7 ");
    item.title = meta ? `${title} (${meta})` : title;
    titleEl.addEventListener("dblclick", (e) => {
      e.stopPropagation();
      startRenameSession(s.sid, titleEl);
    });
    const renameBtn = item.querySelector(".session-rename");
    renameBtn.innerHTML = iconSvg("rename");
    renameBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      startRenameSession(s.sid, titleEl);
    });
    const delBtn = item.querySelector(".session-del");
    delBtn.innerHTML = iconSvg("trash");
    delBtn.addEventListener("click", async (e) => {
      e.stopPropagation();
      if (!confirm("Delete this session? This cannot be undone.")) return;
      const resp = await fetch(`/api/sessions/${encodeURIComponent(s.sid)}`, { method: "DELETE" });
      if (!resp.ok) {
        if (resp.status === 404) {
          // Already gone (e.g. phantom empty session): just resync the list.
          await refreshSessions();
          return;
        }
        let detail = `delete failed (${resp.status})`;
        try { detail = (await resp.json()).detail || detail; } catch { /* keep default */ }
        addErrorMessage(detail);
        return;
      }
      const data = await resp.json().catch(() => ({}));
      if (data.was_active) {
        // The backend already moved the agent to a fresh session; adopt it
        // instead of POSTing /api/sessions again (which stacked a duplicate).
        state.activeSid = data.new_sid || state.activeSid;
        els.messages.innerHTML = "";
        els.messages.appendChild(buildEmptyState());
        closePlanPanel();
        resetLiveTurn();
        els.chatTitle.textContent = "New chat";
      }
      await refreshSessions();
    });
    // Row click opens the session (action buttons stopPropagation first).
    item.addEventListener("click", (e) => {
      if (e.target.closest(".session-actions")) return;
      openSession(s.sid);
    });
    item.addEventListener("keydown", (e) => {
      if (e.key === "Enter") openSession(s.sid);
    });
    els.sessionList.appendChild(item);
  }
  if (!state.sessions.length) {
    const empty = document.createElement("div");
    empty.className = "session-meta";
    empty.style.padding = "10px";
    empty.textContent = "No sessions yet.";
    els.sessionList.appendChild(empty);
  }
}

async function openSession(sid) {
  if (state.busy) return;
  try {
    try {
      await fetch(`/api/sessions/${encodeURIComponent(sid)}/open`, { method: "POST" });
    } catch { /* replay still works read-only */ }
    const resp = await fetch(`/api/sessions/${encodeURIComponent(sid)}/messages`);
    if (!resp.ok) throw new Error("could not load session");
    const data = await resp.json();
    state.activeSid = sid;
    els.messages.innerHTML = "";
    closePlanPanel();
    resetLiveTurn();
    // Show the plan panel on replay ONLY if the saved plan still has
    // unfinished milestones (collapsed card); all-done or no plan stays hidden.
    const savedPlan = data.plan || {};
    const savedMilestones = savedPlan.milestones || [];
    if (savedMilestones.some((m) => planDisplayStatus(m) !== "completed")) {
      renderPlan({ plan: savedPlan.plan || "", milestones: savedMilestones });
      const card = els.planPanel.querySelector(".plan-card");
      if (card) { card.open = false; planState.userCollapsed = true; }
    }
    for (const msg of data.messages || []) {
      renderReplayMessage(msg);
    }
    const sess = state.sessions.find((s) => s.sid === sid);
    els.chatTitle.textContent = fixText(data.title || "")
      || sessionDisplayTitle(sess, sid);
    syncSendButton();
    refreshEditAffordance();
    renderSessions();
    scrollBottom(true);
    closeSidebarMobile();
    refreshTelemetry(); // ring must reflect THIS session, not the previous one
  } catch (err) {
    addErrorMessage(String(err.message || err));
  }
}

async function newChat() {
  if (state.busy) return;
  try {
    const resp = await fetch("/api/sessions", { method: "POST" });
    const data = await resp.json();
    state.activeSid = data.sid;
  } catch { /* keep going with a clean pane */ }
  els.messages.innerHTML = "";
  els.messages.appendChild(els.emptyState || buildEmptyState());
  closePlanPanel();
  resetLiveTurn();
  els.chatTitle.textContent = "New chat";
  syncSendButton();
  refreshSessions();
  closeSidebarMobile();
  refreshTelemetry(); // fresh session => fresh (near-empty) context ring
}

function buildEmptyState() {
  const div = document.createElement("div");
  div.id = "empty-state";
  div.className = "empty-state";
  div.innerHTML = `
    <img class="empty-glyph" src="/static/logo-hero.png" alt="Logicore">
    <h1>How can I help today?</h1>
    <p>Ask anything. The agent can use tools on your machine to get real work done.</p>`;
  return div;
}

/* ------------------------------ settings modal ------------------------------ */

/* Per-provider placeholders, hints and key requirements. */
const PROVIDER_UI = {
  nvidia: {
    endpoint: "https://integrate.api.nvidia.com/v1",
    endpointHint: "NVIDIA NIM OpenAI-compatible endpoint.",
    model: "qwen/qwen4-35b-a3b",
    modelHint: "Any NIM catalog model id (default: qwen/qwen4-35b-a3b).",
    keyRequired: true,
    keyPlaceholder: "leave blank to keep the current key",
  },
  google: {
    endpoint: "https://generativelanguage.googleapis.com/v1beta/openai",
    endpointHint: "Optional - defaults to the Gemini OpenAI-compatible API.",
    model: "gemini-3.5-flash-lite",
    modelHint: "Gemini model id, e.g. gemini-3.5-flash-lite.",
    keyRequired: true,
    keyPlaceholder: "leave blank to keep the current key",
  },
};

function applyProviderUI() {
  const p = PROVIDER_UI[els.setProvider.value] || PROVIDER_UI.nvidia;
  els.setEndpoint.placeholder = p.endpoint;
  els.setModel.placeholder = p.model;
  els.setApikey.placeholder = p.keyPlaceholder;
  els.setEndpointHint.textContent = p.endpointHint;
  els.setModelHint.textContent = p.modelHint;
  const label = els.setApikeyField.querySelector("span");
  if (label) label.textContent = p.keyRequired ? "API Key" : "API Key (optional)";
  els.setApikeyField.classList.toggle("optional", !p.keyRequired);
}

els.setProvider.addEventListener("change", applyProviderUI);

async function openSettings() {
  els.testResult.textContent = "";
  els.testResult.className = "test-result";
  els.setApikey.value = "";
  try {
    const resp = await fetch("/api/config");
    const cfg = await resp.json();
    els.setProvider.value = cfg.provider || "nvidia";
    els.setEndpoint.value = cfg.endpoint || "";
    els.setModel.value = cfg.model || "";
    if (els.setVisionModel) els.setVisionModel.value = cfg.vision_model || "";
    els.setKeyState.textContent = cfg.api_key_set
      ? `Current key: ${cfg.api_key_masked || "set"}`
      : "No key configured.";
  } catch { /* defaults stay */ }
  applyProviderUI();
  els.settingsModal.classList.remove("hidden");
}

function closeSettings() {
  els.settingsModal.classList.add("hidden");
}

/* Topbar provider/model badge: clickable, opens Settings directly. */
function setProviderBadge(cfg) {
  if (!els.providerBadgeText) return;
  const provider = (cfg.provider || "").trim();
  const model = (cfg.model || "").trim();
  els.providerBadgeText.textContent = provider
    ? (model ? `${provider} \u00b7 ${model}` : provider)
    : "no provider";
  els.providerBadge.title = "Open settings (current: " + (provider || "none") + ")";
}

if (els.providerBadge) els.providerBadge.addEventListener("click", openSettings);

function settingsPayload() {
  const payload = {
    provider: els.setProvider.value,
    endpoint: els.setEndpoint.value.trim(),
    model: els.setModel.value.trim(),
    vision_model: els.setVisionModel ? els.setVisionModel.value.trim() : "",
  };
  const key = els.setApikey.value.trim();
  if (key) payload.api_key = key;
  return payload;
}

els.btnSettings.addEventListener("click", openSettings);
els.btnSettingsClose.addEventListener("click", closeSettings);
els.settingsModal.addEventListener("click", (e) => {
  if (e.target === els.settingsModal) closeSettings();
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && !els.settingsModal.classList.contains("hidden")) closeSettings();
});

els.btnTest.addEventListener("click", async () => {
  els.btnTest.disabled = true;
  els.testResult.className = "test-result";
  els.testResult.textContent = "testing\u2026";
  try {
    const resp = await fetch("/api/settings/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(settingsPayload()),
    });
    const data = await resp.json();
    if (data.ok) {
      els.testResult.className = "test-result ok";
      els.testResult.textContent = `\u2713 connected in ${data.latency_ms} ms \u00b7 "${(data.reply_preview || "").slice(0, 40)}"`;
    } else {
      els.testResult.className = "test-result fail";
      els.testResult.textContent = `\u2715 ${data.error || "connection failed"}`;
    }
  } catch (err) {
    els.testResult.className = "test-result fail";
    els.testResult.textContent = `\u2715 ${err.message || err}`;
  } finally {
    els.btnTest.disabled = false;
  }
});

els.btnSettingsSave.addEventListener("click", async () => {
  els.btnSettingsSave.disabled = true;
  try {
    const resp = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(settingsPayload()),
    });
    if (!resp.ok) {
      const data = await resp.json().catch(() => ({}));
      throw new Error(data.detail || `HTTP ${resp.status}`);
    }
    const cfg = await resp.json();
    setProviderBadge(cfg);
    closeSettings();
  } catch (err) {
    els.testResult.className = "test-result fail";
    els.testResult.textContent = `save failed: ${err.message || err}`;
  } finally {
    els.btnSettingsSave.disabled = false;
  }
});

/* ------------------------------ composer ------------------------------ */

function autosize() {
  els.input.style.height = "auto";
  els.input.style.height = Math.min(els.input.scrollHeight, 210) + "px";
}

els.input.addEventListener("input", () => { autosize(); syncSendButton(); });
els.input.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    if (state.busy) { stopGeneration(); return; }
    els.composer.requestSubmit();
  }
});

els.composer.addEventListener("submit", (e) => {
  e.preventDefault();
  if (state.busy) { stopGeneration(); return; }
  sendMessage(els.input.value);
});

els.btnNew.addEventListener("click", newChat);

document.addEventListener("click", (e) => {
  const chip = e.target.closest(".hint-chip");
  if (chip) sendMessage(chip.dataset.prompt || chip.textContent);
});

/* mobile sidebar */
function closeSidebarMobile() {
  els.sidebar.classList.remove("open");
}
els.btnMenu.addEventListener("click", () => els.sidebar.classList.toggle("open"));
els.messages.addEventListener("click", closeSidebarMobile);

/* --------------------- reasoning-effort dropdown --------------------- */
/* Gemini/OpenCode-style selector in the composer: pick how much the model
   should think (Auto / Low / Medium / High). The choice persists server-side
   (web_settings.json) and is sent as ``reasoning_effort`` on every call. */

const EFFORT_LABELS = { "": "Auto", low: "Low", medium: "Medium", high: "High" };

function setEffortUI(effort) {
  const val = (effort || "").toLowerCase();
  if (els.effortLabel) els.effortLabel.textContent = EFFORT_LABELS[val] || "Auto";
  if (els.btnEffort) els.btnEffort.classList.toggle("active", val !== "");
  for (const opt of document.querySelectorAll(".effort-opt")) {
    const selected = (opt.dataset.effort || "") === val;
    opt.classList.toggle("selected", selected);
    opt.setAttribute("aria-checked", selected ? "true" : "false");
    if (selected && els.effortDesc) els.effortDesc.textContent = opt.dataset.desc || "";
  }
}

function closeEffortMenu() {
  if (!els.effortWrap) return;
  els.effortWrap.classList.remove("open");
  els.effortMenu.classList.add("hidden");
  els.btnEffort.setAttribute("aria-expanded", "false");
}

if (els.btnEffort) {
  els.btnEffort.addEventListener("click", (e) => {
    e.stopPropagation();
    const open = els.effortWrap.classList.toggle("open");
    els.effortMenu.classList.toggle("hidden", !open);
    els.btnEffort.setAttribute("aria-expanded", open ? "true" : "false");
  });
  for (const opt of document.querySelectorAll(".effort-opt")) {
    opt.addEventListener("mouseenter", () => {
      if (els.effortDesc) els.effortDesc.textContent = opt.dataset.desc || "";
    });
    opt.addEventListener("click", async (e) => {
      e.stopPropagation();
      const effort = opt.dataset.effort || "";
      setEffortUI(effort); // optimistic
      closeEffortMenu();
      try {
        const resp = await fetch("/api/settings", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ reasoning_effort: effort }),
        });
        if (resp.ok) setEffortUI((await resp.json()).reasoning_effort || "");
      } catch { /* keep optimistic choice */ }
    });
  }
  document.addEventListener("click", (e) => {
    if (els.effortWrap && !els.effortWrap.contains(e.target)) closeEffortMenu();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeEffortMenu();
  });
}

/* ------------------------------ boot ------------------------------ */

/* Double-click the topbar title to rename the active session inline.
   The input swaps in place of the title div; the div is hidden (not
   removed) so the dblclick listener survives. */
els.chatTitle.addEventListener("dblclick", () => {
  if (!state.activeSid) return;
  const input = document.createElement("input");
  input.type = "text";
  input.className = "rename-input";
  input.value = els.chatTitle.textContent || "";
  els.chatTitle.classList.add("hidden");
  els.chatTitle.after(input);
  input.focus();
  input.select();
  let done = false;
  const restore = () => {
    // Idempotent: safe to call even after commit() already set done.
    input.remove();
    els.chatTitle.classList.remove("hidden");
  };
  const commit = async () => {
    if (done) return;
    done = true;
    const title = input.value.trim();
    if (title) {
      try {
        const resp = await fetch(`/api/sessions/${encodeURIComponent(state.activeSid)}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ title }),
        });
        if (resp.ok) {
          for (const s of state.sessions) if (s.sid === state.activeSid) s.title = title;
          els.chatTitle.textContent = title;
        }
      } catch { /* offline: keep local */ }
    }
    renderSessions();
    restore();
  };
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); commit(); }
    else if (e.key === "Escape") { done = true; restore(); }
  });
  input.addEventListener("blur", commit);
});

async function boot() {
  try {
    const resp = await fetch("/api/health");
    const cfg = await resp.json();
    setProviderBadge(cfg);
    setEffortUI(cfg.reasoning_effort || "");
    state.activeSid = cfg.session || null;
    if (cfg.image_support === false) applyImageSupport(false);
  } catch { /* server not reachable yet */ }
  refreshSessions();
  syncSendButton();
  refreshTelemetry(); // initial context-ring snapshot (idle state)
  els.input.focus();
}

boot();