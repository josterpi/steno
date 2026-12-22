"use strict";

// Journal text is always put on the page with textContent, never as HTML.

const WEEKDAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
const MONTHS = ["January", "February", "March", "April", "May", "June", "July",
                "August", "September", "October", "November", "December"];
const PAGE = 7; // days fetched per scroll step

const $ = (id) => document.getElementById(id);
const pad = (n) => String(n).padStart(2, "0");

const state = {
  view: "journal",   // or "todos"
  today: null,
  // The journal shows a window of consecutive days, oldest first.
  days: [],          // [{key, pre_text, entries: [{text, occurrence}]}]
  moreBefore: false, // earlier days exist beyond the window
  moreAfter: false,  // later days exist (after a month jump)
  loadingBefore: false,
  loadingAfter: false,
  loadFailed: null,  // "before" | "after" when a scroll load failed
  generation: 0,     // bumped when the window is replaced, to drop stale loads
  open: new Set(),   // keys of unfolded days
  todos: null,
  journalScroll: 0,
  // The one open editor, or null:
  // {mode: "new"|"edit", text, saving, status, bad,
  //  new:  id, date, template, cursor, todo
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
  const year = state.today && key.slice(0, 4) !== state.today.slice(0, 4) ? ` ${y}` : "";
  return `${WEEKDAYS[date.getDay()]}, ${d} ${MONTHS[m - 1]}${year}`;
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

/** GET JSON, or null on any failure. */
async function getJSON(url) {
  try {
    const response = await fetch(url, { cache: "no-store" });
    return response.ok ? await response.json() : null;
  } catch {
    return null;
  }
}

function failureMessage(result) {
  if (result.status === 0) return "Not saved: no connection. Tap Save to try again.";
  if (result.data.error) return `Not saved: ${result.data.error}`;
  return `Not saved (HTTP ${result.status}). Tap Save to try again.`;
}

// --- Rendering helpers -----------------------------------------------------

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

/** An entry card. onOpen runs when the card is tapped. */
function renderEntry(key, entry, onOpen) {
  const lines = entry.text.replace(/\n$/, "").split("\n");
  let title = lines[0].replace(/^\*\*\* /, "");
  let body = lines.slice(1);

  const article = el("article", "entry");
  article.tabIndex = 0;
  article.setAttribute("role", "button");
  article.addEventListener("click", onOpen);
  article.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && e.target === article) onOpen();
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
      toggleTodo(key, entry);
    });
    toggle.setAttribute("aria-label", keyword[1] === "TODO" ? "Mark done" : "Mark not done");
    heading.append(toggle);
    title = title.slice(keyword[0].length);
  }
  const tags = title.match(TAGS);
  if (tags) title = title.slice(0, tags.index);
  heading.append(el("span", "entry-title", title));
  if (tags) heading.append(el("span", "entry-tags", tags[1]));
  article.setAttribute("aria-label", title);

  article.append(heading);
  if (body.some((line) => line.trim())) article.append(el("pre", "entry-body", body.join("\n")));
  return article;
}

function autosize(textarea) {
  textarea.style.height = "auto";
  textarea.style.height = `${textarea.scrollHeight + 2}px`;
}

let barTimer;
function setBarStatus(text, bad = false, fade = false) {
  $("bar-status").textContent = text;
  $("bar-status").classList.toggle("bad", bad);
  clearTimeout(barTimer);
  if (fade) barTimer = setTimeout(() => { $("bar-status").textContent = ""; }, 3000);
}

// --- Journal view ----------------------------------------------------------

function isEditing(key, entry) {
  const ed = state.editor;
  return ed && ed.mode === "edit" && ed.key === key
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
    if (isEditing(day.key, entry)) {
      body.append(renderEditor());
      editorShown = true;
    } else {
      body.append(renderEntry(day.key, entry, () => startEdit(day.key, entry)));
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

function renderSentinels() {
  const top = $("top-sentinel");
  const bottom = $("bottom-sentinel");
  top.replaceChildren();
  bottom.replaceChildren();
  if (!state.days.length) return;

  if (state.loadingBefore) top.append(el("p", "notice", "Loading earlier days…"));
  else if (state.loadFailed === "before") {
    top.append(button("link", "Could not load earlier days. Tap to try again.", () => loadEarlier(true)));
  } else if (state.moreBefore) {
    top.append(button("link", "Earlier days", () => loadEarlier(true)));
  } else top.append(el("p", "notice", "Start of the journal"));

  if (state.loadingAfter) bottom.append(el("p", "notice", "Loading later days…"));
  else if (state.loadFailed === "after") {
    bottom.append(button("link", "Could not load later days. Tap to try again.", () => loadLater(true)));
  }
  if (state.moreAfter) {
    bottom.append(button("secondary jump-today", "Back to today", () => {
      if (!busyWithOtherEditor()) showRecent();
    }));
  }
}

function renderJournal() {
  $("days").replaceChildren(...state.days.map(renderDay));
  const ed = state.editor;
  $("new-slot").replaceChildren(...(ed && ed.mode === "new" ? [renderEditor()] : []));
  renderSentinels();
}

function render() {
  const journal = state.view === "journal";
  $("journal-view").hidden = !journal;
  $("todos-view").hidden = journal;
  $("view-toggle").textContent = journal ? "Todos" : "Journal";
  if (journal) renderJournal();
  else renderTodos();
  document.body.classList.toggle("composing", !!state.editor);
  const textarea = $("editor-text");
  if (textarea) autosize(textarea);
}

function toggleDay(key) {
  if (state.open.has(key)) state.open.delete(key);
  else state.open.add(key);
  const section = document.querySelector(`.day[data-key="${key}"]`);
  section.classList.toggle("open", state.open.has(key));
  section.querySelector(".day-header").setAttribute("aria-expanded", state.open.has(key));
}

/** Put a day from the server into the window, if it belongs there. */
function upsertDay(day) {
  const i = state.days.findIndex((d) => d.key === day.key);
  if (i >= 0) {
    state.days[i] = day;
    return;
  }
  const first = state.days[0]?.key;
  const last = state.days[state.days.length - 1]?.key;
  const inside = first !== undefined && day.key > first && day.key < last;
  const atEnd = !state.moreAfter && (last === undefined || day.key > last);
  const atStart = !state.moreBefore && first !== undefined && day.key < first;
  if (inside || atEnd || atStart) {
    state.days.push(day);
    state.days.sort((a, b) => (a.key < b.key ? -1 : 1));
  }
}

function ensureToday() {
  const last = state.days[state.days.length - 1];
  if (!state.moreAfter && (!last || last.key < state.today)) {
    state.days.push({ key: state.today, pre_text: "", entries: [] });
  }
}

function pageHeight() {
  return document.documentElement.scrollHeight;
}

function scrollToBottom() {
  window.scrollTo(0, pageHeight());
}

function scrollToDay(key) {
  const section = document.querySelector(`.day[data-key="${key}"]`);
  if (!section) return;
  section.scrollIntoView({ block: "start" });
  section.classList.add("flash");
  setTimeout(() => section.classList.remove("flash"), 1600);
}

// --- Loading ---------------------------------------------------------------

/** The most recent days plus today, scrolled to the bottom. */
async function showRecent() {
  const generation = ++state.generation;
  const today = localDate(new Date());
  const data = await getJSON(`/api/journal?today=${today}`);
  if (generation !== state.generation) return;
  if (!data) {
    if (!state.days.length) {
      $("loading").hidden = false;
      $("loading").textContent = "Could not load the journal. Pull down to try again.";
      $("loading").classList.add("error");
    } else setBarStatus("Could not load the journal.", true);
    return;
  }
  $("loading").hidden = true;
  Object.assign(state, {
    view: "journal", today: data.today, days: data.days, moreBefore: data.more_before,
    moreAfter: false, loadingBefore: false, loadingAfter: false, loadFailed: null,
    open: new Set([data.today]),
  });
  render();
  scrollToBottom();
  checkSentinels();
}

async function jumpToMonth(month, focusKey) {
  if (state.editor && busyWithOtherEditor()) return;
  const generation = ++state.generation;
  setBarStatus("Loading…");
  const data = await getJSON(`/api/month?month=${month}`);
  if (generation !== state.generation) return;
  if (!data) {
    setBarStatus("Could not load that month.", true);
    return;
  }
  setBarStatus("");
  Object.assign(state, {
    view: "journal", days: data.days, moreBefore: data.more_before, moreAfter: data.more_after,
    loadingBefore: false, loadingAfter: false, loadFailed: null,
    open: new Set(focusKey ? [focusKey] : []),
  });
  ensureToday();
  render();
  if (focusKey) scrollToDay(focusKey);
  else window.scrollTo(0, 0);
  checkSentinels();
}

function canLoadMore() {
  // Re-rendering would close an open editor's keyboard, so wait until it's closed.
  return state.view === "journal" && state.days.length && !state.editor;
}

async function loadEarlier(force = false) {
  if (!state.moreBefore || state.loadingBefore || !canLoadMore()) return;
  if (state.loadFailed === "before" && !force) return;
  const generation = state.generation;
  const first = state.days[0].key;
  state.loadingBefore = true;
  state.loadFailed = null;
  renderSentinels();
  const data = await getJSON(`/api/days?before=${first}&count=${PAGE}`);
  if (generation !== state.generation) return;
  state.loadingBefore = false;
  if (!data) {
    state.loadFailed = "before";
    renderSentinels();
    return;
  }
  // Keep the reader's place: whatever is added above pushes the page down
  // by exactly its height, so scroll down by the same amount.
  const height = pageHeight();
  const y = window.scrollY;
  state.days = data.days.concat(state.days);
  state.moreBefore = data.more_before;
  renderJournal();
  window.scrollTo(0, y + pageHeight() - height);
  checkSentinels();
}

async function loadLater(force = false) {
  if (!state.moreAfter || state.loadingAfter || !canLoadMore()) return;
  if (state.loadFailed === "after" && !force) return;
  const generation = state.generation;
  const last = state.days[state.days.length - 1].key;
  state.loadingAfter = true;
  state.loadFailed = null;
  renderSentinels();
  const data = await getJSON(`/api/days?after=${last}&count=${PAGE}`);
  if (generation !== state.generation) return;
  state.loadingAfter = false;
  if (!data) {
    state.loadFailed = "after";
    renderSentinels();
    return;
  }
  state.days = state.days.concat(data.days.filter((d) => d.key <= state.today));
  state.moreAfter = data.more_after && data.days.every((d) => d.key < state.today);
  ensureToday();
  renderJournal();
  checkSentinels();
}

const NEAR = 800; // px from the edge at which more days are fetched

function checkSentinels() {
  requestAnimationFrame(() => {
    if (!canLoadMore()) return;
    if ($("top-sentinel").getBoundingClientRect().bottom > -NEAR) loadEarlier();
    if ($("bottom-sentinel").getBoundingClientRect().top < window.innerHeight + NEAR) loadLater();
  });
}

const observer = new IntersectionObserver((items) => {
  for (const item of items) {
    if (!item.isIntersecting) continue;
    if (item.target.id === "top-sentinel") loadEarlier();
    else loadLater();
  }
}, { rootMargin: `${NEAR}px 0px` });

// --- Month picker ----------------------------------------------------------

async function loadMonths() {
  const data = await getJSON("/api/months");
  if (!data) return;
  const picker = $("month-picker");
  const groups = new Map();
  for (const { month, days } of [...data.months].reverse()) {
    const year = month.slice(0, 4);
    if (!groups.has(year)) {
      const group = document.createElement("optgroup");
      group.label = year;
      groups.set(year, group);
    }
    const option = el("option", undefined, `${MONTHS[Number(month.slice(5)) - 1]} ${year} (${days})`);
    option.value = month;
    groups.get(year).append(option);
  }
  picker.replaceChildren(picker.options[0], ...groups.values());
}

// --- Todos view ------------------------------------------------------------

function renderTodos() {
  const list = $("todo-list");
  if (state.todos === null) {
    list.replaceChildren(el("p", "notice", "Loading…"));
    return;
  }
  if (!state.todos.length) {
    list.replaceChildren(el("p", "notice", "No open todos."));
    return;
  }
  list.replaceChildren(...state.todos.map((todo) => {
    const item = el("div", "todo-item");
    item.append(el("p", "todo-day", dayTitle(todo.key)));
    item.append(renderEntry(todo.key, todo, () => goToDay(todo.key)));
    return item;
  }));
}

async function showTodos() {
  if (state.editor && busyWithOtherEditor()) return;
  state.journalScroll = window.scrollY;
  state.view = "todos";
  state.todos = null;
  render();
  window.scrollTo(0, 0);
  await refreshTodos();
}

async function refreshTodos() {
  const data = await getJSON(`/api/todos?today=${localDate(new Date())}`);
  if (state.view !== "todos") return;
  if (!data) {
    $("todo-list").replaceChildren(el("p", "notice error", "Could not load todos."));
    return;
  }
  state.todos = data.todos;
  renderTodos();
}

function showJournal() {
  state.view = "journal";
  render();
  window.scrollTo(0, state.journalScroll);
  checkSentinels();
}

function goToDay(key) {
  if (state.days.some((d) => d.key === key)) {
    state.view = "journal";
    state.open.add(key);
    render();
    scrollToDay(key);
    checkSentinels();
  } else {
    jumpToMonth(key.slice(0, 7), key);
  }
}

// --- Lists -----------------------------------------------------------------

// "- item", "+ item", "1. item", "1) item", each optionally a "[ ]" checkbox.
// "*" is left out: at the start of a line it is an org heading.
const LIST_ITEM = /^([ \t]*)(?:([-+])|(\d+)([.)]))([ \t]+)(\[[ xX-]\][ \t]+)?/;

/**
 * Called just after a newline was typed at `caret` (so value[caret - 1] is
 * "\n"). Like Google Keep: after a list item, start the next item; after an
 * empty item, end the list by removing that bullet. Returns the edit to make,
 * {start, end, insert}, or null.
 */
function continueList(value, caret) {
  const lineStart = value.lastIndexOf("\n", caret - 2) + 1;
  const line = value.slice(lineStart, caret - 1);
  const m = line.match(LIST_ITEM);
  if (!m) return null;
  if (!line.slice(m[0].length).trim()) {
    // Remove the empty item and the newline just typed: the cursor stays on
    // what is now an empty line.
    return { start: lineStart, end: caret, insert: "" };
  }
  const bullet = m[2] ?? `${Number(m[3]) + 1}${m[4]}`;
  return { start: caret, end: caret, insert: m[1] + bullet + m[5] + (m[6] ? "[ ] " : "") };
}

function applyEdit(textarea, { start, end, insert }) {
  textarea.setSelectionRange(start, end);
  // execCommand keeps the change on the browser's undo stack.
  const done = insert ? document.execCommand?.("insertText", false, insert)
                      : document.execCommand?.("delete");
  if (!done) textarea.setRangeText(insert, start, end, "end");
}

/** If the change from `before` to the textarea's value was one typed newline, continue the list. */
function handleNewline(textarea, before) {
  const value = textarea.value;
  const caret = textarea.selectionStart;
  if (caret !== textarea.selectionEnd || value.length !== before.length + 1) return;
  if (value[caret - 1] !== "\n" || value.slice(0, caret - 1) + value.slice(caret) !== before) return;
  const edit = continueList(value, caret);
  if (edit) applyEdit(textarea, edit);
}

// --- Editing ---------------------------------------------------------------

function renderEditor() {
  const ed = state.editor;
  const form = el("form", "editor");
  form.addEventListener("submit", (e) => { e.preventDefault(); save("normal"); });

  let label = "Editing";
  if (ed.mode === "new") label = ed.todo ? "New todo" : "New entry";
  if (ed.mode === "new" && state.moreAfter) label += " for today";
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
  let applying = false;
  textarea.addEventListener("input", () => {
    if (!applying) {
      applying = true; // applyEdit fires input events of its own
      try { handleNewline(textarea, ed.text); } finally { applying = false; }
    }
    ed.text = textarea.value;
    autosize(textarea);
  });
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

/** True if an editor with changes is open (and says so); closes an unchanged one. */
function busyWithOtherEditor() {
  if (!state.editor) return false;
  if (!editorChanged() && !state.editor.saving) {
    state.editor = null;
    return false;
  }
  if (state.view !== "journal") {
    state.view = "journal";
    render();
  }
  focusEditor(null);
  setEditorStatus("Save or cancel this first.", true);
  return true;
}

function openNew(todo) {
  if (state.editor && state.editor.mode === "new" && !!state.editor.todo === todo) {
    if (state.view !== "journal") showJournal();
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
  state.view = "journal";
  setBarStatus("");
  render();
  focusEditor(state.editor.cursor);
}

function startEdit(key, entry) {
  if (isEditing(key, entry)) return;
  if (busyWithOtherEditor()) return;
  state.editor = {
    mode: "edit", key, original: entry.text, occurrence: entry.occurrence,
    text: entry.text, conflict: null,
  };
  setBarStatus("");
  render();
  focusEditor(null);
}

function closeEditor() {
  state.editor = null;
  render();
  checkSentinels();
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
  const creating = ed.mode === "new" || kind === "asNew";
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
    setBarStatus("Saved", false, true);
    if (creating) loadMonths();
    if (ed.mode === "new" && state.moreAfter) {
      // Saved for today while looking at an older month: go to today.
      await showRecent();
      return;
    }
    upsertDay(result.data.day);
    render();
    if (ed.mode === "new") scrollToBottom();
    checkSentinels();
    return;
  }
  if (result.status === 409 && result.data.day) {
    upsertDay(result.data.day);
    ed.conflict = { current: counterpart(result.data.day, ed.original) };
    render();
    setEditorStatus("Not saved.", true);
    document.querySelector(".editor").scrollIntoView({ block: "start" });
    return;
  }
  document.querySelectorAll(".editor button").forEach((b) => { b.disabled = false; });
  setEditorStatus(failureMessage(result), true);
}

async function toggleTodo(key, entry) {
  setBarStatus("Saving…");
  const result = await api("POST", "/api/entries/toggle", {
    date: key, original: entry.text, occurrence: entry.occurrence, now: localDateTime(new Date()),
  });
  if (result.ok || (result.status === 409 && result.data.day)) {
    upsertDay(result.data.day);
    if (state.view === "journal") render();
    else await refreshTodos();
    if (result.ok) setBarStatus("Saved", false, true);
    else setBarStatus("Not saved: that entry had changed. Showing it as it is now.", true);
  } else {
    setBarStatus(failureMessage(result).replace(" Tap Save to try again.", ""), true);
  }
}

// --- Start -----------------------------------------------------------------

$("add-entry").addEventListener("click", () => openNew(false));
$("add-todo").addEventListener("click", () => openNew(true));
$("view-toggle").addEventListener("click", () => (state.view === "journal" ? showTodos() : showJournal()));
$("month-picker").addEventListener("change", (e) => {
  const month = e.target.value;
  e.target.value = "";
  e.target.blur();
  if (month) jumpToMonth(month);
});
observer.observe($("top-sentinel"));
observer.observe($("bottom-sentinel"));
showRecent();
loadMonths();
