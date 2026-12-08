"use strict";
// Minecraft Forge AI — Phase 1 browser client. No build step: plain JS.

const $ = (sel) => document.querySelector(sel);
const state = { token: "", meta: null, projects: [], project: null, convs: [], conv: null, providers: [], streaming: false };

// ---- token storage (browser storage can be unavailable; fall back to memory) ----
const store = {
  get(k) { try { return localStorage.getItem(k) || ""; } catch { return ""; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch { /* memory only */ } },
  del(k) { try { localStorage.removeItem(k); } catch { /* ignore */ } },
};

function toast(msg) {
  const t = $("#toast"); t.textContent = msg; t.hidden = false;
  clearTimeout(toast.timer); toast.timer = setTimeout(() => (t.hidden = true), 3000);
}
function esc(s) { return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); }
function openModal(id) { $(id).hidden = false; }
function closeModals() { document.querySelectorAll(".modal").forEach((m) => { if (m.id !== "modal-login") m.hidden = true; }); }

async function api(path, opts = {}) {
  const headers = { ...(opts.headers || {}) };
  if (state.token) headers.Authorization = `Bearer ${state.token}`;
  if (opts.json !== undefined) { headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(opts.json); }
  const res = await fetch(`/api${path}`, { ...opts, headers });
  if (res.status === 401) { showLogin("Token was rejected."); throw new Error("unauthorized"); }
  if (opts.raw) return res;
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

// ---- login ----
function showLogin(err = "") { $("#login-error").textContent = err; openModal("#modal-login"); }
$("#login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  state.token = $("#login-token").value.trim();
  try { await api("/meta"); store.set("forge-token", state.token); $("#modal-login").hidden = true; await boot(); }
  catch (err) { if (err.message !== "unauthorized") $("#login-error").textContent = err.message; }
});

// ---- mobile tabs ----
document.querySelectorAll("[data-go]").forEach((b) => b.addEventListener("click", () => ($("#app").dataset.tab = b.dataset.go)));
document.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", closeModals));

// ---- projects ----
async function loadProjects() {
  state.projects = await api("/projects");
  const ul = $("#project-list");
  ul.innerHTML = state.projects.length ? "" : '<li class="muted small">No projects yet</li>';
  for (const p of state.projects) {
    const li = document.createElement("li");
    li.className = state.project && state.project.id === p.id ? "active" : "";
    li.innerHTML = `${esc(p.name)}<span class="sub">${esc(p.edition)} · ${esc(p.framework)} · ${esc(p.mc_version)}</span>`;
    li.addEventListener("click", () => openProject(p.id));
    ul.appendChild(li);
  }
}

function fillFrameworks() {
  const form = $("#project-form");
  const list = state.meta.frameworks[form.edition.value] || [];
  form.framework.innerHTML = list.map((f) => `<option value="${f}">${f}</option>`).join("");
}
$("#btn-new-project").addEventListener("click", () => { $("#project-form").reset(); fillFrameworks(); $("#project-error").textContent = ""; openModal("#modal-project"); });
$("#project-form").edition.addEventListener("change", fillFrameworks);
$("#project-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target;
  try {
    const p = await api("/projects", { method: "POST", json: {
      name: f.name.value, description: f.description.value, edition: f.edition.value,
      mc_version: f.mc_version.value, framework: f.framework.value } });
    closeModals(); await loadProjects(); await openProject(p.id);
  } catch (err) { $("#project-error").textContent = err.message; }
});

async function openProject(id) {
  state.project = await api(`/projects/${id}`);
  store.set("forge-project", id);
  const p = state.project;
  $("#chat-project-name").textContent = p.name;
  $("#project-info").innerHTML = `
    <dt>Edition</dt><dd>${esc(p.edition)}</dd><dt>Version</dt><dd>${esc(p.mc_version)}</dd>
    <dt>Framework</dt><dd>${esc(p.framework)}</dd><dt>About</dt><dd>${esc(p.description || "—")}</dd>`;
  renderHistory(p.history);
  ["#btn-new-file", "#btn-delete-project", "#input", "#btn-send"].forEach((s) => ($(s).disabled = false));
  await Promise.all([loadProjects(), loadTree(), loadConversations()]);
  $("#app").dataset.tab = "chat";
}

$("#btn-delete-project").addEventListener("click", async () => {
  const p = state.project; if (!p) return;
  const typed = window.prompt(`This deletes "${p.name}" and all its files. It cannot be undone.\nType the project name to confirm:`);
  if (typed === null) return;
  try {
    await api(`/projects/${p.id}?confirm=${encodeURIComponent(typed)}`, { method: "DELETE" });
    state.project = null; store.del("forge-project"); location.reload();
  } catch (err) { toast(err.message); }
});

// ---- files ----
function renderHistory(items) {
  $("#history").innerHTML = (items || []).map((h) =>
    `<li>${new Date(h.created_at * 1000).toLocaleString()} · ${esc(h.kind)} · ${esc(h.detail)}</li>`).join("");
}
async function loadTree() {
  const [tree, detail] = await Promise.all([api(`/projects/${state.project.id}/tree`), api(`/projects/${state.project.id}`)]);
  renderHistory(detail.history);
  const ul = $("#file-tree");
  ul.innerHTML = tree.length ? "" : '<li class="dir">No files yet</li>';
  for (const f of tree) {
    const depth = f.path.split("/").length - 1;
    const li = document.createElement("li");
    li.className = f.type;
    li.style.paddingLeft = `${6 + depth * 14}px`;
    li.textContent = (f.type === "dir" ? "▸ " : "") + f.path.split("/").pop();
    li.title = f.path;
    if (f.type === "file") li.addEventListener("click", () => openEditor(f.path));
    ul.appendChild(li);
  }
}

$("#btn-new-file").addEventListener("click", () => {
  const path = window.prompt("New file path (e.g. src/main/resources/plugin.yml):");
  if (path) openEditor(path.trim(), "");
});

// Editor: Monaco from the CDN when reachable, a plain textarea otherwise.
const editor = { monaco: null, instance: null, path: "", loading: null };
function languageFor(path) {
  const ext = path.split(".").pop().toLowerCase();
  return ({ java: "java", kt: "kotlin", kts: "kotlin", json: "json", mcmeta: "json", yml: "yaml", yaml: "yaml",
    js: "javascript", ts: "typescript", py: "python", xml: "xml", md: "markdown", toml: "ini", properties: "ini" })[ext] || "plaintext";
}
function loadMonaco() {
  if (editor.loading) return editor.loading;
  editor.loading = new Promise((resolve) => {
    const base = "https://cdn.jsdelivr.net/npm/monaco-editor@0.52.2/min/vs";
    const s = document.createElement("script");
    const timer = setTimeout(() => resolve(null), 8000);
    s.src = `${base}/loader.js`;
    s.onerror = () => { clearTimeout(timer); resolve(null); };
    s.onload = () => {
      window.require.config({ paths: { vs: base } });
      window.require(["vs/editor/editor.main"], () => { clearTimeout(timer); resolve(window.monaco); }, () => { clearTimeout(timer); resolve(null); });
    };
    document.head.appendChild(s);
  });
  return editor.loading;
}
async function openEditor(path, preset) {
  let content = preset;
  if (content === undefined) {
    try { content = (await api(`/projects/${state.project.id}/file?path=${encodeURIComponent(path)}`)).content; }
    catch (err) { toast(err.message); return; }
  }
  editor.path = path;
  $("#editor-path").textContent = path;
  $("#editor-state").textContent = "";
  openModal("#modal-editor");
  const host = $("#editor-host");
  host.innerHTML = "";
  editor.instance = null;
  const monaco = await loadMonaco();
  if (monaco) {
    editor.instance = monaco.editor.create(host, { value: content, language: languageFor(path), theme: "vs-dark",
      automaticLayout: true, minimap: { enabled: false }, fontSize: 13 });
  } else {
    const ta = document.createElement("textarea"); ta.value = content; ta.spellcheck = false; host.appendChild(ta);
  }
}
function editorValue() { return editor.instance ? editor.instance.getValue() : $("#editor-host textarea").value; }
async function saveFile(path, content) {
  await api(`/projects/${state.project.id}/file?path=${encodeURIComponent(path)}`, { method: "PUT", json: { content } });
  await loadTree();
}
$("#editor-save").addEventListener("click", async () => {
  try { await saveFile(editor.path, editorValue()); $("#editor-state").textContent = "Saved"; }
  catch (err) { $("#editor-state").textContent = err.message; }
});
$("#editor-delete").addEventListener("click", async () => {
  if (!window.confirm(`Delete ${editor.path}? This cannot be undone.`)) return;
  try { await api(`/projects/${state.project.id}/file?path=${encodeURIComponent(editor.path)}&confirm=true`, { method: "DELETE" }); closeModals(); await loadTree(); }
  catch (err) { toast(err.message); }
});

// ---- chat ----
async function loadConversations(selectId) {
  state.convs = await api(`/projects/${state.project.id}/conversations`);
  if (!state.convs.length) state.convs = [await api(`/projects/${state.project.id}/conversations`, { method: "POST", json: {} })];
  const sel = $("#conv-select");
  sel.innerHTML = state.convs.map((c) => `<option value="${c.id}">${esc(c.title)}</option>`).join("");
  sel.value = selectId || state.convs[0].id;
  await openConversation(sel.value);
}
$("#conv-select").addEventListener("change", (e) => openConversation(e.target.value));
$("#btn-new-chat").addEventListener("click", async () => {
  if (!state.project) return;
  const c = await api(`/projects/${state.project.id}/conversations`, { method: "POST", json: {} });
  await loadConversations(c.id);
});

async function openConversation(id) {
  state.conv = await api(`/conversations/${id}`);
  const box = $("#messages");
  box.innerHTML = "";
  if (!state.conv.messages.length) box.innerHTML = '<div class="empty">Ask for a feature, paste an error, or describe a plugin idea.</div>';
  for (const m of state.conv.messages) addMessage(m.role, m.content, m.error, m.model);
}

// Minimal, safe markdown: fenced code blocks, headings, bold, inline code, paragraphs.
function renderMarkdown(text, streaming) {
  const out = [];
  const parts = text.split(/```/);
  parts.forEach((part, i) => {
    if (i % 2 === 1) {
      const nl = part.indexOf("\n");
      const lang = nl >= 0 ? part.slice(0, nl).trim() : "";
      const code = nl >= 0 ? part.slice(nl + 1) : part;
      // Path hint: the last "File: …" line written before this block.
      const before = parts[i - 1] || "";
      const m = before.match(/File:\s*`?([\w./\-]+)`?\s*$/);
      const closed = i < parts.length - 1 || !streaming;
      out.push(`<div class="code"><div class="bar"><span>${esc(m ? m[1] : lang || "code")}</span>${closed
        ? `<span><button class="btn small" data-copy>Copy</button> <button class="btn small" data-save="${esc(m ? m[1] : "")}">Save to project</button></span>` : ""}</div><pre><code>${esc(code)}</code></pre></div>`);
    } else {
      const blocks = part.split(/\n{2,}/).map((b) => b.trim()).filter(Boolean);
      for (const b of blocks) {
        let h = esc(b).replace(/`([^`\n]+)`/g, "<code>$1</code>").replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
        if (/^#{1,3} /.test(b)) out.push(`<h4>${h.replace(/^#{1,3} /, "")}</h4>`);
        else out.push(`<p>${h.replace(/\n/g, "<br>")}</p>`);
      }
    }
  });
  return out.join("");
}

function addMessage(role, content, error, model) {
  const box = $("#messages");
  box.querySelector(".empty")?.remove();
  const div = document.createElement("div");
  div.className = `msg ${role}`;
  div.innerHTML = `<div class="who">${role === "user" ? "You" : `Forge AI${model ? ` · ${esc(model)}` : ""}`}</div><div class="body"></div>`;
  const body = div.querySelector(".body");
  body.innerHTML = role === "user" ? `<p>${esc(content).replace(/\n/g, "<br>")}</p>` : renderMarkdown(content, false);
  if (error) body.insertAdjacentHTML("beforeend", `<div class="err">⚠ ${esc(error)}</div>`);
  box.appendChild(div);
  box.scrollTop = box.scrollHeight;
  return body;
}

$("#messages").addEventListener("click", async (e) => {
  const btn = e.target.closest("button"); if (!btn) return;
  const code = btn.closest(".code")?.querySelector("code")?.textContent ?? "";
  if (btn.hasAttribute("data-copy")) {
    try { await navigator.clipboard.writeText(code); toast("Copied"); } catch { toast("Copy not allowed here"); }
  } else if (btn.hasAttribute("data-save")) {
    const path = window.prompt("Save to which file in the project?", btn.dataset.save || "");
    if (!path) return;
    try { await saveFile(path.trim(), code); toast(`Saved ${path.trim()}`); } catch (err) { toast(err.message); }
  }
});

$("#input").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) $("#composer").requestSubmit();
});
$("#composer").addEventListener("submit", async (e) => {
  e.preventDefault();
  const text = $("#input").value.trim();
  if (!text || !state.conv || state.streaming) return;
  state.streaming = true; $("#btn-send").disabled = true; $("#input").value = "";
  addMessage("user", text);
  const body = addMessage("assistant", "");
  body.classList.add("cursor");
  let reply = "";
  try {
    const res = await api(`/conversations/${state.conv.id}/messages`, { method: "POST", json: { message: text }, raw: true });
    if (!res.ok) { const d = await res.json().catch(() => ({})); throw new Error(d.error || `HTTP ${res.status}`); }
    const reader = res.body.getReader(); const dec = new TextDecoder(); let buf = "";
    for (;;) {
      const { value, done } = await reader.read(); if (done) break;
      buf += dec.decode(value, { stream: true });
      let idx;
      while ((idx = buf.indexOf("\n\n")) >= 0) {
        const raw = buf.slice(0, idx); buf = buf.slice(idx + 2);
        const ev = (raw.match(/^event: (.*)$/m) || [])[1];
        const data = JSON.parse((raw.match(/^data: (.*)$/m) || [, "{}"])[1]);
        if (ev === "token") { reply += data.text; body.innerHTML = renderMarkdown(reply, true); $("#messages").scrollTop = $("#messages").scrollHeight; }
        else if (ev === "start") body.parentElement.querySelector(".who").textContent = `Forge AI · ${data.model}`;
        else if (ev === "error") body.insertAdjacentHTML("beforeend", `<div class="err">⚠ ${esc(data.message)}</div>`);
      }
    }
    body.innerHTML = renderMarkdown(reply, false) + (body.querySelector(".err")?.outerHTML || "");
  } catch (err) {
    body.insertAdjacentHTML("beforeend", `<div class="err">⚠ ${esc(err.message)}</div>`);
  } finally {
    body.classList.remove("cursor"); state.streaming = false; $("#btn-send").disabled = false;
    if (state.conv) { const cid = state.conv.id; loadConversations(cid).catch(() => {}); }
  }
});

// ---- model settings ----
async function loadProviders() {
  state.providers = await api("/providers");
  const ul = $("#provider-list");
  ul.innerHTML = "";
  for (const p of state.providers) {
    const li = document.createElement("li");
    li.innerHTML = `<div class="row between"><span>${esc(p.name)}${p.is_default ? " <span class='muted small'>(default)</span>" : ""}</span>
      <span class="row gap"><button class="btn small" data-test>Test</button><button class="btn small" data-edit>Edit</button><button class="btn small danger" data-del>✕</button></span></div>
      <span class="sub">${esc(p.model)} @ ${esc(p.base_url)}</span><span class="sub" data-result></span>`;
    li.querySelector("[data-test]").addEventListener("click", async () => {
      const r = await api(`/providers/${p.id}/health`).catch((e) => ({ ok: false, detail: e.message }));
      li.querySelector("[data-result]").textContent = (r.ok ? "✓ " : "✗ ") + r.detail;
    });
    li.querySelector("[data-edit]").addEventListener("click", () => {
      const f = $("#provider-form");
      for (const k of ["id", "name", "base_url", "model", "api_key_env"]) f[k].value = p[k] || "";
      f.is_default.checked = p.is_default;
    });
    li.querySelector("[data-del]").addEventListener("click", async () => {
      if (!window.confirm(`Remove provider "${p.name}"?`)) return;
      try { await api(`/providers/${p.id}`, { method: "DELETE" }); await loadProviders(); } catch (err) { toast(err.message); }
    });
    ul.appendChild(li);
  }
  checkModel();
}
async function checkModel() {
  const def = state.providers.find((p) => p.is_default) || state.providers[0];
  if (!def) return;
  const r = await api(`/providers/${def.id}/health`).catch((e) => ({ ok: false, detail: e.message }));
  $("#model-dot").className = `status-dot ${r.ok ? "ok" : "bad"}`;
  $("#model-status").textContent = `${def.model}: ${r.detail}`;
}
$("#btn-settings").addEventListener("click", async () => { openModal("#modal-settings"); await loadProviders(); });
$("#provider-reset").addEventListener("click", () => $("#provider-form").reset());
$("#provider-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target;
  const json = { name: f.name.value, base_url: f.base_url.value, model: f.model.value, api_key_env: f.api_key_env.value, is_default: f.is_default.checked };
  try {
    if (f.id.value) await api(`/providers/${f.id.value}`, { method: "PUT", json });
    else await api("/providers", { method: "POST", json });
    f.reset(); $("#provider-error").textContent = ""; await loadProviders();
  } catch (err) { $("#provider-error").textContent = err.message; }
});

// ---- boot ----
async function boot() {
  state.meta = await api("/meta");
  await loadProjects();
  state.providers = await api("/providers");
  checkModel();
  const last = store.get("forge-project");
  if (last && state.projects.some((p) => p.id === last)) await openProject(last);
  else $("#app").dataset.tab = "projects";
}

(async () => {
  state.token = store.get("forge-token");
  try { await boot(); } catch (err) { if (err.message !== "unauthorized") toast(err.message); }
})();
