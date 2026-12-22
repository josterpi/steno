"use strict";

// Journal text is always put on the page with textContent, never as HTML.

const WEEKDAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
const MONTHS = ["January", "February", "March", "April", "May", "June", "July",
                "August", "September", "October", "November", "December"];

const $ = (id) => document.getElementById(id);
const pad = (n) => String(n).padStart(2, "0");

const state = {
  today: null,
  days: [],          // [{key, pre_text, entries: [{text, occurrence}]}], oldest first
  open: new Set(),   // keys of unfolded days
  // The one open editor, or null:
  // {mode: "new"|"edit", text, saving, status, bad,
  //  new:  id, date, template, cursor
  //  edit: key, original, occurrence, conflict: null | {current: entry|null}, newId}
  editor: null,
};

// --- Dates -----------------------------------------------------------------

function localDate(d) {
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

function localDateTime(d) {
  return `${localDate(d)}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function orgTimestamp(d) {
  return `[${localDate(d)} ${WEEKDAYS[d.getDay()].slice(0, 3)} ${pad(d.getHours())}:${pad(d.getMinutes())}]`;
}

function dayTitle(key) {
  const [y, m, d] = key.split("-").map(Number);
  const date = new Date(y, m - 1, d);
  return `${WEEKDAYS[date.getDay()]}, ${d} ${MONTHS[m - 1]}`;
}

function newId() {
  if (crypto.randomUUID) return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

// --- Server ----------------------------------------------------------------

async function api(method, url, body) {
  try {
    const response = await fetch(url, {
      method,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await response.json().catch(() => ({}));
    return { ok: response.ok, status: response.status, data };
  } catch {
    return { ok: false, status: 0, data: {} };
  }
}

function failureMessage(result) {
  if (result.status === 0) return "Not saved: no connection. Tap Save to try again.";
  if (result.data.error) return `Not saved: ${result.data.error}`;
  return `Not saved (HTTP ${result.status}). Tap Save to try again.`;
}

// --- Rendering -------------------------------------------------------------

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function button(className, text, onClick) {
  const b = el("button", className, text);
  b.type = "button";
  b.addEventListener("click", onClick);
  return b;
}

const TIMESTAMP_LINE = /^\[\d{4}-\d{2}-\d{2} \w{3} (\d{1,2}:\d{2})\]$/;
const TAGS = /\s+(:[\w@#%:]+:)\s*$/;

function renderEntry(day, entry) {
  const lines = entry.text.replace(/\n$/, "").split("\n");
  let title = lines[0].replace(/^\*\*\* /, "");
  let body = lines.slice(1);

  const article = el("article", "entry");
  article.tabIndex = 0;
  article.setAttribute("role", "button");
  article.setAttribute("aria-label", `Edit entry: ${title}`);
  article.addEventListener("click", () => startEdit(day, entry));
  article.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && e.target === article) startEdit(day, entry);
  });

  const heading = el("h3", "entry-heading");
  const time = body.length && body[0].match(TIMESTAMP_LINE);
  if (time) {
    heading.append(el("span", "entry-time", time[1]));
    body = body.slice(1);
  }
  const keyword = title.match(/^(TODO|DONE)(?=\s|$)\s*/);
  if (keyword) {
    const toggle = button(`keyword ${keyword[1]}`, keyword[1], (e) => {
      e.stopPropagation();
      toggleTodo(day, entry);
    });
    toggle.setAttribute("aria-label", keyword[1] === "TODO" ? "Mark done" : "Mark not done");
    heading.append(toggle);
    title = title.slice(keyword[0].length);
  }
  const tags = title.match(TAGS);
  if (tags) title = title.slice(0, tags.index);
  heading.append(el("span", "entry-title", title));
  if (tags) heading.append(el("span", "entry-tags", tags[1]));

  article.append(heading);
  if (body.some((line) => line.trim())) article.append(el("pre", "entry-body", body.join("\n")));
  return article;
}

function isEditing(day, entry) {
  const ed = state.editor;
  return ed && ed.mode === "edit" && ed.key === day.key
    && ed.original === entry.text && ed.occurrence === entry.occurrence;
}

function renderDay(day) {
  const open = state.open.has(day.key);
  const section = el("section", "day");
  section.dataset.key = day.key;
  section.classList.toggle("open", open);
  section.classList.toggle("today", day.key === state.today);

  const header = button("day-header", undefined, () => toggleDay(day.key));
  header.setAttribute("aria-expanded", open);
  header.append(el("span", "day-title", dayTitle(day.key)));
  const n = day.entries.length;
  header.append(el("span", "day-count", n === 1 ? "1 entry" : `${n} entries`));

  const body = el("div", "day-body");
  if (day.pre_text.trim()) body.append(el("pre", "pre-text", day.pre_text.replace(/\n$/, "")));
  let editorShown = false;
  for (const entry of day.entries) {
    if (isEditing(day, entry)) {
      body.append(renderEditor());
      editorShown = true;
    } else {
      body.append(renderEntry(day, entry));
    }
  }
  // An entry being edited that is no longer in the day (changed elsewhere):
  // keep the editor, with the unsaved text, at the end of the day.
  const ed = state.editor;
  if (!editorShown && ed && ed.mode === "edit" && ed.key === day.key) body.append(renderEditor());
  if (!body.children.length) body.append(el("p", "empty", "Nothing yet today."));

  section.append(header, body);
  return section;
}

function renderEditor() {
  const ed = state.editor;
  const form = el("form", "editor");
  form.addEventListener("submit", (e) => { e.preventDefault(); save("normal"); });

  const label = ed.mode === "new" ? (ed.todo ? "New todo" : "New entry") : "Editing";
  form.append(el("label", "editor-label", label));

  if (ed.conflict) {
    const box = el("div", "conflict");
    if (ed.conflict.current) {
      box.append(el("p", "conflict-title", "This entry was changed elsewhere. The file now has:"));
      box.append(el("pre", "conflict-text", ed.conflict.current.text.replace(/\n$/, "")));
      box.append(el("p", "conflict-hint", "Your unsaved version is below."));
    } else {
      box.append(el("p", "conflict-title",
        "This entry was changed or removed elsewhere, and it is no longer in the file. "
        + "The day as it is now is shown above. Your unsaved version is below."));
    }
    form.append(box);
  }

  const textarea = el("textarea", "editor-text");
  textarea.id = "editor-text";
  textarea.value = ed.text;
  textarea.rows = 4;
  textarea.setAttribute("autocapitalize", "sentences");
  textarea.setAttribute("autocorrect", "on");
  textarea.spellcheck = true;
  textarea.setAttribute("aria-label", label);
  textarea.addEventListener("input", () => { ed.text = textarea.value; autosize(textarea); });
  form.append(textarea);

  const actions = el("div", "editor-actions");
  const status = el("span", "status", ed.status || "");
  status.id = "editor-status";
  status.setAttribute("role", "status");
  status.classList.toggle("bad", !!ed.bad);
  actions.append(status);
  if (ed.conflict) {
    const row = el("div", "conflict-actions");
    if (ed.conflict.current) row.append(button("primary", "Replace it with mine", () => save("overwrite")));
    row.append(button("secondary", "Save mine as a new entry", () => save("asNew")));
    row.append(button("secondary", "Discard mine", () => closeEditor()));
    actions.append(row);
  } else {
    actions.append(button("secondary", "Cancel", cancelEditor));
    const saveButton = el("button", "primary", "Save");
    saveButton.type = "submit";
    actions.append(saveButton);
  }
  form.append(actions);
  return form;
}

function render() {
  $("days").replaceChildren(...state.days.map(renderDay));
  const ed = state.editor;
  $("new-slot").replaceChildren(...(ed && ed.mode === "new" ? [renderEditor()] : []));
  document.body.classList.toggle("composing", !!ed);
  const textarea = $("editor-text");
  if (textarea) autosize(textarea);
}

function autosize(textarea) {
  textarea.style.height = "auto";
  textarea.style.height = `${textarea.scrollHeight + 2}px`;
}

function toggleDay(key) {
  if (state.open.has(key)) state.open.delete(key);
  else state.open.add(key);
  const section = document.querySelector(`.day[data-key="${key}"]`);
  section.classList.toggle("open", state.open.has(key));
  section.querySelector(".day-header").setAttribute("aria-expanded", state.open.has(key));
}

function replaceDay(day) {
  const i = state.days.findIndex((d) => d.key === day.key);
  if (i >= 0) state.days[i] = day;
  else {
    state.days.push(day);
    state.days.sort((a, b) => (a.key < b.key ? -1 : 1));
  }
  state.open.add(day.key);
}

function scrollToBottom() {
  window.scrollTo(0, document.documentElement.scrollHeight);
}

let barTimer;
function setBarStatus(text, bad = false, fade = false) {
  $("bar-status").textContent = text;
  $("bar-status").classList.toggle("bad", bad);
  clearTimeout(barTimer);
  if (fade) barTimer = setTimeout(() => { $("bar-status").textContent = ""; }, 3000);
}

function setEditorStatus(text, bad = false) {
  const ed = state.editor;
  if (!ed) return;
  ed.status = text;
  ed.bad = bad;
  const node = $("editor-status");
  if (node) {
    node.textContent = text;
    node.classList.toggle("bad", bad);
  }
}

// --- Loading ---------------------------------------------------------------

async function load() {
  const today = localDate(new Date());
  try {
    const response = await fetch(`/api/journal?today=${today}`, { cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    state.today = data.today;
    state.days = data.days;
    state.open = new Set([data.today]);
    $("loading").remove();
    render();
    scrollToBottom();
  } catch (error) {
    $("loading").textContent = `Could not load the journal (${error.message}). Pull down to try again.`;
    $("loading").classList.add("error");
  }
}

// --- Editing ---------------------------------------------------------------

function focusEditor(cursor) {
  const textarea = $("editor-text");
  if (!textarea) return;
  // Focus inside the tap handler, so phones open the keyboard.
  textarea.focus({ preventScroll: true });
  const at = cursor ?? textarea.value.length;
  textarea.setSelectionRange(at, at);
  textarea.closest("form").scrollIntoView({ block: "nearest" });
}

function editorChanged() {
  const ed = state.editor;
  if (!ed) return false;
  return ed.text !== (ed.mode === "new" ? ed.template : ed.original);
}

function busyWithOtherEditor() {
  if (!state.editor) return false;
  if (!editorChanged() && !state.editor.saving) {
    state.editor = null;
    return false;
  }
  focusEditor(null);
  setEditorStatus("Save or cancel this first.", true);
  return true;
}

function openNew(todo) {
  if (state.editor && state.editor.mode === "new" && !!state.editor.todo === todo) {
    focusEditor(null);
    return;
  }
  if (busyWithOtherEditor()) return;
  const now = new Date();
  const template = todo ? "*** TODO \n" : `*** \n${orgTimestamp(now)}\n`;
  state.editor = {
    mode: "new", todo, id: newId(), date: localDate(now), template, text: template,
    cursor: todo ? 9 : 4,
  };
  setBarStatus("");
  render();
  focusEditor(state.editor.cursor);
}

function startEdit(day, entry) {
  if (isEditing(day, entry)) return;
  if (busyWithOtherEditor()) return;
  state.editor = {
    mode: "edit", key: day.key, original: entry.text, occurrence: entry.occurrence,
    text: entry.text, conflict: null,
  };
  setBarStatus("");
  render();
  focusEditor(null);
}

function closeEditor() {
  state.editor = null;
  render();
}

function cancelEditor() {
  if (editorChanged() && !confirm("Discard your changes?")) return;
  closeEditor();
}

/** Best guess at which entry in the day is the one we were editing. */
function counterpart(day, original) {
  const wanted = original.split("\n").filter((l) => l.trim());
  let best = null;
  let bestScore = 0;
  for (const entry of day.entries) {
    const lines = new Set(entry.text.split("\n"));
    let score = wanted.filter((l) => lines.has(l)).length;
    if (entry.text.split("\n")[0] === original.split("\n")[0]) score += 1000;
    if (score > bestScore) { best = entry; bestScore = score; }
  }
  return best;
}

// kind: "normal", "overwrite" (replace the conflicting current version), "asNew"
async function save(kind) {
  const ed = state.editor;
  if (!ed || ed.saving) return;
  if (ed.mode === "edit" && kind === "normal" && ed.text === ed.original) {
    closeEditor();
    return;
  }
  ed.saving = true;
  setEditorStatus("Saving…");
  document.querySelectorAll(".editor button").forEach((b) => { b.disabled = true; });

  let result;
  if (ed.mode === "new") {
    result = await api("POST", "/api/entries", { id: ed.id, date: ed.date, text: ed.text });
  } else if (kind === "asNew") {
    ed.newId ??= newId();
    result = await api("POST", "/api/entries", { id: ed.newId, date: ed.key, text: ed.text });
  } else {
    const target = kind === "overwrite" ? ed.conflict.current
                                        : { text: ed.original, occurrence: ed.occurrence };
    result = await api("PUT", "/api/entries", {
      date: ed.key, original: target.text, occurrence: target.occurrence, text: ed.text,
    });
  }
  ed.saving = false;
  if (state.editor !== ed) return;

  if (result.ok) {
    state.editor = null;
    replaceDay(result.data.day);
    render();
    setBarStatus("Saved", false, true);
    return;
  }
  if (result.status === 409 && result.data.day) {
    replaceDay(result.data.day);
    ed.conflict = { current: counterpart(result.data.day, ed.original) };
    render();
    setEditorStatus("Not saved.", true);
    document.querySelector(".editor").scrollIntoView({ block: "start" });
    return;
  }
  document.querySelectorAll(".editor button").forEach((b) => { b.disabled = false; });
  setEditorStatus(failureMessage(result), true);
}

async function toggleTodo(day, entry) {
  setBarStatus("Saving…");
  const result = await api("POST", "/api/entries/toggle", {
    date: day.key, original: entry.text, occurrence: entry.occurrence, now: localDateTime(new Date()),
  });
  if (result.ok) {
    replaceDay(result.data.day);
    render();
    setBarStatus("Saved", false, true);
  } else if (result.status === 409 && result.data.day) {
    replaceDay(result.data.day);
    render();
    setBarStatus("Not saved: that entry had changed. Showing it as it is now.", true);
  } else {
    setBarStatus(failureMessage(result).replace(" Tap Save to try again.", ""), true);
  }
}

// --- Start -----------------------------------------------------------------

$("add-entry").addEventListener("click", () => openNew(false));
$("add-todo").addEventListener("click", () => openNew(true));
load();
