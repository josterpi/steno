"use strict";

// Journal text is always put on the page with textContent, never as HTML.

const WEEKDAYS = ["Sun", "Mon", "Tues", "Wed", "Thurs", "Fri", "Sat"];
const MONTHS = ["January", "February", "March", "April", "May", "June", "July",
                "August", "September", "October", "November", "December"];
const PAGE = 7; // days fetched per scroll step

const $ = (id) => document.getElementById(id);
const pad = (n) => String(n).padStart(2, "0");

const state = {
  view: "journal",   // or "todos"
  today: null,
  loaded: false,     // the journal has been fetched at least once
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
  //  edit: key, original, occurrence, conflict: null | {current: entry|null}, copyId
  //  opened: what Discard goes back to: the entry's text, or null to remove it
  //  sent: texts sent to the server without an answer yet; it may have any of them
  //  clean: the text last saved}
  // A new entry becomes an edit of itself once it is first saved.
  editor: null,
  // New entries whose first save failed for lack of a connection, retried
  // until the server confirms them: [{id, date, text, sent, attempts, next, error}].
  outbox: [],
  inFlight: 0,       // saves under way
  savedAt: 0,        // time of the last confirmed save
  conflicts: [],     // Syncthing conflict files
};

// --- Storage ---------------------------------------------------------------
//
// The open editor (the draft) and the outbox live in localStorage, so a
// reload, a closed tab or a dead battery loses nothing. Each is cleared only
// once the server has confirmed the save (or the user discards it).

const DRAFT_KEY = "steno.draft";
const OUTBOX_KEY = "steno.outbox";
let storageWorks = true;

function readStored(key, fallback) {
  try {
    const raw = localStorage.getItem(key);
    return raw ? JSON.parse(raw) : fallback;
  } catch {
    return fallback;
  }
}

function writeStored(key, value) {
  try {
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, JSON.stringify(value));
    storageWorks = true;
  } catch {
    if (storageWorks) {
      storageWorks = false;
      renderSyncStatus();
    }
  }
}

function persistDraft() {
  const ed = state.editor;
  if (!ed) {
    writeStored(DRAFT_KEY, null);
    return;
  }
  const { saving, status, bad, note, finish, retryTimer, retryKind, ...keep } = ed;
  writeStored(DRAFT_KEY, keep);
}

function persistOutbox() {
  writeStored(OUTBOX_KEY, state.outbox.length ? state.outbox : null);
}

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
  const year = state.today && key.slice(0, 4) !== state.today.slice(0, 4) ? `, ${y}` : "";
  return `${MONTHS[m - 1]} ${d}${year} (${WEEKDAYS[date.getDay()]})`;
}

function newId() {
  if (crypto.randomUUID) return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

// --- Server ----------------------------------------------------------------

async function api(method, url, body) {
  try {
    const json = JSON.stringify(body);
    const response = await fetch(url, {
      method,
      headers: { "Content-Type": "application/json" },
      body: json,
      keepalive: json.length < 20000, // goes on if the app is closed; browsers allow 64 KB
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
  if (result.status === 0) return "Not saved: no connection. Tap Done to try again.";
  if (result.data.error) return `Not saved: ${result.data.error}`;
  return `Not saved (HTTP ${result.status}). Tap Done to try again.`;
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

/** Add text to a node, with its org links as links. */
function appendText(node, text) {
  for (const piece of orgLinks(text)) {
    if (!piece.href) {
      node.append(piece.text);
      continue;
    }
    const a = el("a", "org-link", piece.text);
    a.href = piece.href;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    a.addEventListener("click", (e) => e.stopPropagation()); // must not open the editor
    node.append(a);
  }
  return node;
}

const TIMESTAMP_LINE = /^\[\d{4}-\d{2}-\d{2} \w{3} (\d{1,2}:\d{2})\]$/;
const TAGS = /\s+(:[\w@#%:]+:)\s*$/;

/** An entry. onOpen runs when it is tapped. */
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
  heading.append(appendText(el("span", "entry-title"), title));
  if (tags) heading.append(el("span", "entry-tags", tags[1]));
  article.setAttribute("aria-label", plainLinks(title));

  article.append(heading);
  if (body.some((line) => line.trim())) article.append(renderBody(key, entry, body, lines.length - body.length));
  return article;
}

/** Entry text, with "- [ ]" items as checkboxes. `first` is the body's line number in the entry. */
function renderBody(key, entry, body, first) {
  const pre = el("pre", "entry-body");
  let text = ""; // since the last checkbox: a link may continue on the next line
  body.forEach((line, i) => {
    if (i) text += "\n";
    const m = line.match(LIST_ITEM);
    if (!m || !/^\[[ xX]\]/.test(m[6] ?? "")) { // "[-]" (partly done) stays as text
      text += line;
      return;
    }
    const at = m[0].length - m[6].length;
    const rest = line.slice(at + 3);
    const box = el("input");
    box.type = "checkbox";
    box.checked = line[at + 1] !== " ";
    box.setAttribute("aria-label", plainLinks(rest.trim()));
    box.addEventListener("change", () => tickItem(key, entry, first + i, at + 1, box));
    // The label is a larger tap target. Taps on it must not open the editor.
    const target = el("label", "check");
    target.addEventListener("click", (e) => e.stopPropagation());
    target.append(box);
    appendText(pre, text + (m[2] ? m[1] : line.slice(0, at))); // the box replaces a "-", not a number
    pre.append(target);
    text = rest;
  });
  return appendText(pre, text);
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
  if (day.pre_text.trim()) body.append(appendText(el("pre", "pre-text"), day.pre_text.replace(/\n$/, "")));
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
  for (const item of state.outbox.filter((o) => o.date === day.key)) body.append(renderPending(item));
  if (!body.children.length) body.append(el("p", "empty", "Nothing yet today."));

  section.append(header, body);
  return section;
}

function renderSentinels() {
  const top = $("top-sentinel");
  const bottom = $("bottom-sentinel");
  top.replaceChildren();
  bottom.replaceChildren();
  if (!state.loaded || !state.days.length) return;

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

/** An outbox entry: shown in its day, not editable until the server has it. */
function renderPending(item) {
  const card = renderEntry(item.date, { text: item.text, occurrence: -1 }, () => {
    setBarStatus(item.error ? `Not saved: ${item.error}` : "This entry is not saved yet. It will be retried.", true);
  });
  card.classList.add("pending");
  card.querySelectorAll(".keyword, .check input").forEach((k) => { k.disabled = true; });
  const note = el("p", "pending-note", item.error ? `Not saved: ${item.error}` : "Not saved yet. Retrying…");
  if (item.error) note.append(" ", button("link", "Edit it", () => reopenOutboxItem(item)));
  card.append(note);
  return card;
}

function renderJournal() {
  $("days").replaceChildren(...state.days.map(renderDay));
  const ed = state.editor;
  // A new entry goes below the days. So does a restored edit whose day is
  // not in the window, so it is never hidden.
  const orphanEdit = ed && ed.mode === "edit" && !state.days.some((d) => d.key === ed.key);
  $("new-slot").replaceChildren(...(ed && (ed.mode === "new" || orphanEdit) ? [renderEditor()] : []));
  renderSentinels();
}

function render() {
  const typing = document.activeElement?.id === "editor-text" ? document.activeElement : null;
  const journal = state.view === "journal";
  $("journal-view").hidden = !journal;
  $("todos-view").hidden = journal;
  $("view-toggle").textContent = journal ? "Todos" : "Journal";
  if (journal) renderJournal();
  else renderTodos();
  renderSyncStatus();
  renderConflicts();
  document.body.classList.toggle("composing", !!state.editor);
  const textarea = $("editor-text");
  if (textarea) autosize(textarea);
  // The editor was drawn anew: keep the cursor where it was.
  if (textarea && typing && textarea !== typing && textarea.value === typing.value) {
    textarea.focus({ preventScroll: true });
    textarea.setSelectionRange(typing.selectionStart, typing.selectionEnd);
  }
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

let resumeTimer = null;

/**
 * Coming back to the app: an installed app can stay open for days. Load the
 * journal if that has not worked yet, or if the date has changed.
 */
async function resume() {
  clearTimeout(resumeTimer);
  if (state.loaded && state.today === localDate(new Date())) return;
  if (document.visibilityState === "visible" && state.view === "journal" && !state.editor) await showRecent(true);
  if (!state.loaded) scheduleResume();
}

function scheduleResume() {
  clearTimeout(resumeTimer);
  resumeTimer = setTimeout(resume, 10000);
}

/**
 * The most recent days plus today, scrolled to the bottom. In the background,
 * give way to an editor opened or a view changed in the meantime.
 */
async function showRecent(background = false) {
  const generation = ++state.generation;
  const today = localDate(new Date());
  const data = await getJSON(`/api/journal?today=${today}`);
  if (generation !== state.generation) return;
  if (background && (state.editor || state.view !== "journal")) return;
  if (!data) {
    if (!state.loaded) {
      // New entries can still be written: they wait in the outbox.
      state.today = today;
      state.open.add(today);
      $("loading").hidden = false;
      $("loading").textContent = "Could not load the journal. Trying again… You can still add entries.";
      $("loading").classList.add("error");
      scheduleResume();
    } else setBarStatus("Could not load the journal.", true);
    return;
  }
  $("loading").hidden = true;
  setBarStatus("");
  state.conflicts = data.conflicts || [];
  Object.assign(state, {
    view: "journal", loaded: true, today: data.today, days: data.days, moreBefore: data.more_before,
    moreAfter: false, loadingBefore: false, loadingAfter: false, loadFailed: null,
    open: new Set([...data.days.map((d) => d.key), data.today]),
  });
  for (const item of state.outbox) ensureDay(item.date);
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
  $("loading").hidden = true;
  Object.assign(state, {
    view: "journal", loaded: true, days: data.days, moreBefore: data.more_before, moreAfter: data.more_after,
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
const LIST_ITEM = /^([ \t]*)(?:([-+])|(\d+)([.)]))([ \t]+)(\[[ xX-]\](?:[ \t]+|$))?/;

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

// Lines that stay directly under a heading: its timestamp, or CLOSED: and the like.
const UNDER_HEADING = /^\s*(\[\d{4}-\d{2}-\d{2} [^\]]*\]\s*$|(CLOSED|SCHEDULED|DEADLINE):)/;

/**
 * Make the line at `caret` a checkbox item. From a heading or the timestamp
 * under it, start a new item below them instead. Returns {start, end, insert,
 * caret}, or null if the line already has a checkbox.
 */
function addCheckbox(value, caret) {
  const lines = value.split("\n");
  let n = value.slice(0, caret).split("\n").length - 1;
  const startOf = (i) => lines.slice(0, i).reduce((sum, l) => sum + l.length + 1, 0);
  const isHeading = (i) => /^\*+ /.test(lines[i]);
  let top = n;
  while (top > 0 && UNDER_HEADING.test(lines[top])) top--;
  if (isHeading(top)) {
    n = top + 1;
    while (n < lines.length && UNDER_HEADING.test(lines[n])) n++;
    if (n === lines.length) return { start: value.length, end: value.length, insert: "\n- [ ] ", caret: value.length + 7 };
    const at = startOf(n);
    // Above existing text, the new item needs a line of its own.
    return { start: at, end: at, insert: lines[n].trim() ? "- [ ] \n" : "- [ ] ", caret: at + 6 };
  }
  const m = lines[n].match(LIST_ITEM);
  if (m?.[6]) return null;
  const at = startOf(n) + (m ? m[0].length : lines[n].match(/^[ \t]*/)[0].length);
  const insert = m ? "[ ] " : "- [ ] ";
  return { start: at, end: at, insert, caret: Math.max(caret, at) + insert.length };
}

/** The current time as an org timestamp, in place of the selection. */
function addTimestamp(value, start, end) {
  const space = start > 0 && !/\s/.test(value[start - 1]) ? " " : "";
  const insert = space + orgTimestamp(new Date());
  return { start, end, insert, caret: start + insert.length };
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
  if (ed.mode === "edit" && !state.days.some((d) => d.key === ed.key)) label = `Editing an entry from ${dayTitle(ed.key)}`;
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
    if (ed.status === "Saved.") setEditorStatus("");
    persistDraft();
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
    const tool = (text, name, change) => {
      const b = button("secondary tool", text, () => {
        const edit = change(textarea.value, textarea.selectionStart, textarea.selectionEnd);
        textarea.focus({ preventScroll: true });
        if (!edit) return;
        applyEdit(textarea, edit);
        textarea.setSelectionRange(edit.caret, edit.caret);
        textarea.dispatchEvent(new Event("input")); // in case applyEdit fired none
      });
      b.addEventListener("mousedown", (e) => e.preventDefault()); // keep the keyboard open
      b.setAttribute("aria-label", name);
      b.title = name;
      return b;
    };
    const tools = el("div", "editor-tools");
    tools.append(tool("☑", "Add a checkbox", addCheckbox), tool("[🕒]", "Add the date and time", addTimestamp));
    actions.append(tools, button("secondary", "Discard", discardEditor));
    const saveButton = el("button", "primary", "Done");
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
  revealEditor();
}

/** Scroll the editor into the visible part of the page. */
function revealEditor() {
  const textarea = $("editor-text");
  if (!textarea) return;
  const form = textarea.closest("form");
  const room = (window.visualViewport?.height ?? window.innerHeight) - document.querySelector(".top").offsetHeight;
  if (form.offsetHeight <= room) form.scrollIntoView({ block: "nearest" });
  // Too tall to fit: show the end if typing there, else leave it to the browser.
  else if (textarea.selectionStart === textarea.value.length) form.scrollIntoView({ block: "end" });
}

/** The keyboard opens some time after the focus, and covers what was in view. */
function watchKeyboard() {
  const viewport = window.visualViewport;
  if (!viewport) return;
  let settled = viewport.height;
  let timer;
  viewport.addEventListener("resize", () => {
    clearTimeout(timer);
    timer = setTimeout(() => {
      const shrunk = settled - viewport.height;
      settled = viewport.height;
      // A small change is the browser's address bar, which moves while scrolling.
      if (shrunk > 100 && document.activeElement === $("editor-text")) revealEditor();
    }, 100);
  });
}

function editorChanged() {
  const ed = state.editor;
  if (!ed || ed.text === ed.clean) return false;
  const base = ed.mode === "new" ? ed.template : ed.original;
  return ed.text !== base && !sameEntry(trimLineEnds(ed.text), ed.mode === "new" ? trimLineEnds(base) : base);
}

/** True if the open editor has text the journal may not have. */
function unsaved() {
  return editorChanged() || !!state.editor?.sent?.length;
}

/** True if an editor with changes is open (and says so); closes an unchanged one. */
function busyWithOtherEditor() {
  if (!state.editor) return false;
  if (!unsaved() && !state.editor.saving) {
    state.editor = null;
    return false;
  }
  if (state.view !== "journal") {
    state.view = "journal";
    render();
  }
  focusEditor(null);
  setEditorStatus("Tap Done or Discard first.", true);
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
  persistDraft();
  setBarStatus("");
  render();
  focusEditor(state.editor.cursor);
}

function startEdit(key, entry) {
  if (isEditing(key, entry)) return;
  if (busyWithOtherEditor()) return;
  state.editor = {
    mode: "edit", key, original: entry.text, occurrence: entry.occurrence,
    text: entry.text, opened: entry.text, conflict: null,
  };
  persistDraft();
  setBarStatus("");
  render();
  focusEditor(null);
}

function closeEditor() {
  if (state.editor) clearTimeout(state.editor.retryTimer);
  state.editor = null;
  persistDraft();
  render();
  checkSentinels();
}

/**
 * Undo everything done in this editor, including what was saved on the way:
 * remove a new entry, or put an edited one back as it was when opened.
 */
async function discardEditor() {
  const ed = state.editor;
  const written = () => ed.sent?.length
    || (ed.mode === "edit" && (ed.opened === null || ed.original !== ed.opened));
  if (!editorChanged() && !written() && !ed.saving) return closeEditor();
  const isNew = ed.mode === "new" || ed.opened === null;
  if (!confirm(isNew ? "Discard this entry?" : "Discard your changes?")) return;
  ed.finish = false;
  if (ed.saving) await lastSave;
  if (state.editor !== ed || ed.conflict) return;
  if (!written()) return closeEditor();

  clearTimeout(ed.retryTimer);
  ed.retryTimer = null;
  ed.saving = true;
  state.inFlight++;
  renderSyncStatus();
  setEditorStatus("Discarding…");
  enableEditorButtons(false);
  const date = ed.mode === "new" ? ed.date : ed.key;
  const target = ed.mode === "edit" ? { text: ed.original, occurrence: ed.occurrence } : null;
  const result = await sendEntry({ id: ed.id, date, text: isNew ? null : ed.opened, sent: ed.sent, target });
  ed.saving = false;
  state.inFlight--;
  if (result.ok) {
    upsertDay(result.data.day);
    closeEditor();
    return;
  }
  if (result.status === 409 && result.data.day) {
    showConflict(ed, result.data.day);
    return;
  }
  enableEditorButtons(true);
  renderSyncStatus();
  setEditorStatus(failureMessage(result).replace("Not saved", "Not discarded").replace("Tap Done", "Tap Discard"), true);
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

/**
 * Without the spaces phone keyboards leave at the ends of lines. A heading
 * with no title keeps the space after its stars: without it, it is not a heading.
 */
function trimLineEnds(text) {
  return text.replace(/(^\*+ )?[ \t]*$/gm, "$1");
}

/** Entry text as the server stores it after an edit: \n endings, final newline. */
function serverForm(text) {
  const t = text.replace(/\r\n?/g, "\n");
  return t.endsWith("\n") ? t : `${t}\n`;
}

function isOffline(result) {
  return result.status === 0 || result.status >= 500;
}

/** The same entry, apart from blank lines at its end, which the server may trim. */
function sameEntry(a, b) {
  return serverForm(a).trimEnd() === serverForm(b).trimEnd();
}

function lastMatch(day, texts) {
  return day.entries.filter((e) => texts.some((t) => sameEntry(e.text, t))).at(-1);
}

/**
 * Save `text` as a new entry (no `target`) or over the entry `target`; with
 * text null, remove the entry. The answer to an earlier save may have been
 * lost, so if the server refuses because the entry is not as expected, look for
 * one of our own texts (`sent`) in the day, and carry on from there.
 */
async function sendEntry({ id, date, text, sent, target }) {
  for (let tries = 1; ; tries++) {
    const ref = target && { original: target.text, occurrence: target.occurrence };
    let result;
    if (text === null) result = await api("POST", "/api/entries/discard", { id, date, ...ref });
    else if (target) result = await api("PUT", "/api/entries", { date, text, ...ref });
    else result = await api("POST", "/api/entries", { id, date, text });
    if (result.status !== 409 || !result.data.day || tries === 4) return result;
    const ours = lastMatch(result.data.day, sent ?? []);
    if (!ours) return result;
    if (text !== null && sameEntry(ours.text, text)) {
      return { ok: true, status: 200, data: { day: result.data.day, entry: ours } };
    }
    target = ours;
  }
}

function showConflict(ed, day) {
  upsertDay(day);
  const lookFor = ed.mode === "new" ? ed.text : ed.original;
  if (ed.mode === "new") Object.assign(ed, { mode: "edit", key: ed.date, original: ed.text, occurrence: 0, opened: null });
  ed.conflict = { current: counterpart(day, lookFor) };
  persistDraft();
  render();
  setEditorStatus("Not saved.", true);
  document.querySelector(".editor").scrollIntoView({ block: "start" });
}

/** Wait before retry number n (1, 2, ...). */
function backoff(n) {
  return [2, 5, 10, 30, 60][Math.min(n, 5) - 1] * 1000;
}

function ensureDay(key) {
  if (key && !state.days.some((d) => d.key === key)) upsertDay({ key, pre_text: "", entries: [] });
}

function enableEditorButtons(on) {
  document.querySelectorAll(".editor button").forEach((b) => { b.disabled = !on; });
}

let lastSave = Promise.resolve();

// kind: "normal", "overwrite" (replace the conflicting current version), "asNew",
// or "auto", which leaves the editor open
function save(kind) {
  const ed = state.editor;
  if (!ed) return lastSave;
  if (ed.saving) {
    if (kind !== "auto") ed.finish = true; // Done, during an automatic save
    return lastSave;
  }
  lastSave = saveEditor(ed, kind);
  return lastSave;
}

/** Save what is in the editor and keep it open: the app may be about to close. */
function autosave() {
  const ed = state.editor;
  // Known to be offline: the draft on this phone has the text.
  if (!ed || ed.saving || ed.conflict || !unsaved() || navigator.onLine === false) return;
  save("auto");
}

/** Close the editor after its text is in the journal. */
async function finishEditor(ed) {
  state.editor = null;
  persistDraft();
  setBarStatus("Saved", false, true);
  refreshConflicts();
  if (ed.opened === null && state.moreAfter) {
    // Saved for today while looking at an older month: go to today.
    await showRecent();
    return;
  }
  render();
  if (ed.opened === null) scrollToBottom();
  checkSentinels();
}

async function saveEditor(ed, kind) {
  clearTimeout(ed.retryTimer);
  ed.retryTimer = null;
  if (kind === "normal" && !unsaved()) {
    if (ed.mode === "edit" && ed.opened === null) await finishEditor(ed); // saved automatically before
    else closeEditor();
    return;
  }
  const typed = ed.text;
  const text = trimLineEnds(typed);
  ed.saving = true;
  ed.sent = [...(ed.sent ?? []).filter((t) => t !== text), text];
  persistDraft(); // before sending, in case the answer never gets here
  state.inFlight++;
  renderSyncStatus();
  setEditorStatus("Saving…");
  if (kind !== "auto") enableEditorButtons(false);

  await ticksSaved; // the text being edited may include a tick still on its way
  const wasNew = ed.mode === "new";
  const creating = wasNew || kind === "asNew";
  if (kind === "asNew") ed.copyId ??= newId();
  const id = kind === "asNew" ? ed.copyId : ed.id;
  const date = wasNew ? ed.date : ed.key;
  let target = null;
  if (kind === "overwrite") target = ed.conflict.current;
  else if (!creating) target = { text: ed.original, occurrence: ed.occurrence };
  const result = await sendEntry({ id, date, text, sent: ed.sent, target });
  ed.saving = false;
  state.inFlight--;
  const closing = kind !== "auto" || !!ed.finish;
  ed.finish = false;
  if (state.editor !== ed) {
    renderSyncStatus();
    return;
  }

  if (result.ok) {
    const entry = result.data.entry ?? lastMatch(result.data.day, [text]);
    const redraw = wasNew || !!ed.conflict;
    Object.assign(ed, {
      mode: "edit", key: date, original: entry?.text ?? serverForm(text), occurrence: entry?.occurrence ?? 0,
      clean: typed, sent: [], conflict: null, attempts: 0,
    });
    if (wasNew) ed.opened = null;
    state.savedAt = Date.now();
    upsertDay(result.data.day);
    if (creating) loadMonths();
    if (closing && !editorChanged()) {
      await finishEditor(ed);
      return;
    }
    persistDraft();
    if (redraw) render(); // it now belongs in its day
    else renderSyncStatus();
    if (closing) {
      await saveEditor(ed, "normal"); // typed on while it was being saved
      return;
    }
    setEditorStatus(ed.note ?? (editorChanged() ? "" : "Saved."));
    if (document.visibilityState === "hidden" && editorChanged()) await saveEditor(ed, "auto");
    return;
  }
  if (closing && creating && isOffline(result)) {
    // No connection: the entry goes to the outbox and is retried with the
    // same ID (so never added twice) and the time it was written. The editor
    // is free for the next one.
    state.outbox.push({
      id, date, text: trimLineEnds(ed.text), sent: ed.sent, attempts: 1, next: Date.now() + backoff(1),
    });
    persistOutbox();
    state.editor = null;
    persistDraft();
    ensureDay(date);
    render();
    if (wasNew) scrollToBottom();
    setBarStatus("No connection. Saved on this phone; it will be sent when the connection is back.", true);
    scheduleOutbox();
    return;
  }
  if (result.status === 409 && result.data.day) {
    showConflict(ed, result.data.day);
    return;
  }
  enableEditorButtons(true);
  if (isOffline(result)) {
    // The editor stays open (the text is in the draft) and retries.
    ed.attempts = (ed.attempts || 0) + 1;
    const wait = backoff(ed.attempts);
    ed.retryKind = closing && kind === "auto" ? "normal" : kind;
    ed.retryTimer = setTimeout(() => save(ed.retryKind), wait);
    persistDraft();
    const why = result.status === 0 ? "no connection" : "server error";
    setEditorStatus(`Not saved: ${why}. Retrying in ${wait / 1000} s, or tap Done.`, true);
    renderSyncStatus();
    return;
  }
  ed.sent = ed.sent.filter((t) => t !== text); // refused, so not in the journal
  persistDraft();
  setEditorStatus(failureMessage(result), true);
  renderSyncStatus();
}

/** Back in the app, or back online: try again at once. */
function retryEditor() {
  const ed = state.editor;
  if (ed?.retryTimer) save(ed.retryKind);
  else if (ed?.sent?.length) autosave();
}

// Ticks show at once and are saved one after another, because each save names
// the entry by the text the one before it left.
let ticks = []; // waiting or being saved: [{key, entry, box, original, occurrence, text}]
let ticksSaved = Promise.resolve();

/** Tick or untick the checkbox whose mark is at `column` of `line` in the entry. */
function tickItem(key, entry, line, column, box) {
  const lines = entry.text.split("\n");
  lines[line] = lines[line].slice(0, column) + (box.checked ? "X" : " ") + lines[line].slice(column + 1);
  const tick = { key, entry, box, original: entry.text, occurrence: entry.occurrence, text: lines.join("\n") };
  entry.text = tick.text;
  recount(key);
  ticks.push(tick);
  setBarStatus("Saving…");
  ticksSaved = ticksSaved.then(() => saveTick(tick));
}

/** Identical entries in a day are told apart by their count, which a tick can change. */
function recount(key) {
  const entries = state.view === "todos" ? (state.todos ?? []).filter((t) => t.key === key)
                                         : state.days.find((d) => d.key === key)?.entries ?? [];
  const seen = new Map();
  for (const e of entries) {
    e.occurrence = seen.get(e.text) ?? 0;
    seen.set(e.text, e.occurrence + 1);
  }
}

async function saveTick(tick) {
  if (!ticks.includes(tick)) return; // undone when an earlier one failed
  const { key, original, occurrence, text } = tick;
  const result = await api("PUT", "/api/entries", { date: key, original, occurrence, text });
  if (result.ok) {
    ticks.shift();
    // Redraw after the last one: the answer to this one lacks the ticks still waiting.
    if (ticks.length) return;
    state.savedAt = Date.now();
    await showChangedDay(result.data.day);
    setBarStatus("Saved", false, true);
    return;
  }
  // Undo this tick and those waiting behind it.
  for (const t of ticks.reverse()) {
    t.entry.text = t.original;
    t.entry.occurrence = t.occurrence;
    t.box.checked = !t.box.checked;
    recount(t.key);
  }
  ticks = [];
  if (result.status === 409 && result.data.day) {
    await showChangedDay(result.data.day);
    setBarStatus("Not saved: that entry had changed. Showing it as it is now.", true);
  } else {
    setBarStatus(failureMessage(result).replace(" Tap Done to try again.", ""), true);
  }
}

async function showChangedDay(day) {
  upsertDay(day);
  if (state.view === "journal") refreshDay(day.key);
  else await refreshTodos();
}

async function toggleTodo(key, entry) {
  setBarStatus("Saving…");
  await ticksSaved;
  const result = await api("POST", "/api/entries/toggle", {
    date: key, original: entry.text, occurrence: entry.occurrence, now: localDateTime(new Date()),
  });
  if (result.ok || (result.status === 409 && result.data.day)) {
    await showChangedDay(result.data.day);
    if (result.ok) setBarStatus("Saved", false, true);
    else setBarStatus("Not saved: that entry had changed. Showing it as it is now.", true);
  } else {
    setBarStatus(failureMessage(result).replace(" Tap Done to try again.", ""), true);
  }
}

/** Re-draw one day, unless the open editor is in it (that would close the keyboard). */
function refreshDay(key) {
  if (state.view !== "journal") return;
  const day = state.days.find((d) => d.key === key);
  const section = document.querySelector(`.day[data-key="${key}"]`);
  if (!day) return;
  if (section && !section.contains($("editor-text"))) section.replaceWith(renderDay(day));
  else if (!section && !state.editor) render();
  // Otherwise it is drawn when the editor closes.
}

// --- Outbox ----------------------------------------------------------------

let outboxTimer = null;
let flushing = false;

function scheduleOutbox() {
  clearTimeout(outboxTimer);
  const due = state.outbox.filter((o) => !o.error).map((o) => o.next);
  renderSyncStatus();
  if (due.length) outboxTimer = setTimeout(() => flushOutbox(), Math.max(0, Math.min(...due) - Date.now()));
}

async function flushOutbox(now = false) {
  if (flushing) return;
  flushing = true;
  try {
    for (const item of [...state.outbox]) {
      if (item.error || (!now && item.next > Date.now())) continue;
      state.inFlight++;
      renderSyncStatus();
      const result = await sendEntry(item);
      state.inFlight--;
      if (result.ok) {
        state.outbox = state.outbox.filter((o) => o.id !== item.id);
        persistOutbox();
        state.savedAt = Date.now();
        upsertDay(result.data.day);
        refreshDay(item.date);
        loadMonths();
      } else if (isOffline(result)) {
        item.attempts += 1;
        item.next = Date.now() + backoff(item.attempts);
        persistOutbox();
        break; // still offline: don't hammer the rest
      } else {
        // The server refused it (e.g. the text is not a valid entry): it needs a person.
        item.error = result.data.error || `HTTP ${result.status}`;
        persistOutbox();
        refreshDay(item.date);
      }
    }
  } finally {
    flushing = false;
    scheduleOutbox();
  }
}

/** Put a refused outbox entry back in the editor to fix. */
function reopenOutboxItem(item) {
  if (busyWithOtherEditor()) return;
  state.outbox = state.outbox.filter((o) => o.id !== item.id);
  persistOutbox();
  state.editor = {
    mode: "new", todo: false, id: item.id, date: item.date, template: "", text: item.text, sent: item.sent, cursor: null,
    status: `Not saved: ${item.error}`, bad: true,
  };
  state.view = "journal";
  persistDraft();
  render();
  focusEditor(null);
}

// --- Status and conflicts --------------------------------------------------

function renderSyncStatus() {
  const node = $("sync-status");
  const stuck = state.outbox.filter((o) => o.error).length;
  const waiting = state.outbox.length - stuck + (state.editor?.retryTimer ? 1 : 0);
  let text = "✓ All saved";
  let kind = "ok";
  if (!storageWorks) [text, kind] = ["⚠ Drafts not kept", "bad"];
  else if (stuck) [text, kind] = [`⚠ ${stuck} need${stuck === 1 ? "s" : ""} attention`, "bad"];
  else if (state.inFlight) [text, kind] = ["Saving…", "busy"];
  else if (waiting) [text, kind] = [`⚠ ${waiting} not saved`, "bad"];
  else if (Date.now() - state.savedAt < 4000) text = "✓ Saved";
  node.textContent = text;
  node.className = `sync-status ${kind}`;
  node.title = {
    bad: "Tap for details",
    busy: "Saving to the journal",
    ok: "Everything is in the journal file",
  }[kind];
}

function syncStatusTapped() {
  const stuck = state.outbox.find((o) => o.error);
  if (!storageWorks) {
    setBarStatus("This browser is not letting the page store drafts (private mode?). Unsaved text can be lost.", true);
  } else if (stuck) {
    reopenOutboxItem(stuck);
  } else if (state.outbox.length) {
    setBarStatus("Retrying now…");
    flushOutbox(true);
  } else if (state.editor?.retryTimer) {
    save("normal");
  }
}

// Dismissing the banner remembers which conflict files it named. A new one
// brings the banner back; until then a red icon in the top bar stands in for it.
const DISMISSED_KEY = "steno.dismissedConflicts";

function conflictsDismissed() {
  const dismissed = readStored(DISMISSED_KEY, []);
  return state.conflicts.every((name) => dismissed.includes(name));
}

function dismissConflicts() {
  writeStored(DISMISSED_KEY, state.conflicts);
  renderConflicts();
}

function showConflicts() {
  writeStored(DISMISSED_KEY, null);
  renderConflicts();
}

function renderConflicts() {
  const banner = $("conflict-banner");
  const any = state.conflicts.length > 0;
  const dismissed = any && conflictsDismissed();
  banner.hidden = !any || dismissed;
  $("conflict-icon").hidden = !dismissed;
  if (!any) writeStored(DISMISSED_KEY, null); // all resolved: forget
  if (banner.hidden) return;
  const items = state.conflicts.map((name) => el("code", undefined, name));
  const list = el("span", "banner-files");
  items.forEach((item, i) => list.append(...(i ? [", ", item] : [item])));
  banner.replaceChildren(
    el("strong", undefined, "Syncthing conflict. "),
    "Conflict copy: ", list, ". ",
    "The app keeps using the main file. Compare the two in Emacs, merge what you need, then delete the copy.",
  );
  const close = button("banner-close", "×", dismissConflicts);
  close.setAttribute("aria-label", "Hide this until there is a new conflict");
  close.title = "Hide (a red ⚠ stays in the top bar)";
  banner.prepend(close);
}

async function refreshConflicts() {
  const data = await getJSON("/api/conflicts");
  if (!data) return;
  state.conflicts = data.conflicts;
  renderConflicts();
}

// --- Start -----------------------------------------------------------------

/**
 * Take what another app shared (/?title=...&text=...&url=...). It opens as a
 * new entry, not saved yet; if there is unsaved text in the editor, that stays
 * and the share goes to the outbox as an entry of its own. Either way it is
 * stored before it leaves the address, so a reload neither loses nor repeats it.
 */
function takeShare() {
  const now = new Date();
  const timestamp = orgTimestamp(now);
  const entry = shareEntry(Object.fromEntries(new URLSearchParams(location.search)), timestamp);
  if (!entry) return;
  const id = newId();
  const date = localDate(now);
  if (unsaved()) {
    state.outbox.push({ id, date, text: trimLineEnds(entry.text), attempts: 0, next: Date.now() });
    persistOutbox();
    state.editor.note = "The page you shared is a separate entry. This one is still open.";
    state.editor.status = state.editor.note;
  } else {
    // The blank template, not the shared text: a share counts as unsaved text.
    const template = `*** \n${timestamp}\n`;
    state.editor = { mode: "new", todo: false, id, date, template, text: entry.text, cursor: entry.cursor };
    persistDraft();
  }
  history.replaceState(null, "", location.pathname);
}

async function start() {
  state.outbox = readStored(OUTBOX_KEY, []);
  const draft = readStored(DRAFT_KEY, null);
  if (draft && draft.mode) {
    state.editor = { ...draft, status: "Restored your unsaved text.", bad: false };
    if (draft.mode === "edit" && draft.opened === undefined) state.editor.opened = draft.original;
    // Already in the journal: open the journal, not the editor.
    if (draft.mode === "edit" && !draft.conflict && !unsaved()) state.editor = null;
    persistDraft();
  }
  const restored = state.editor;
  takeShare();
  // Show the editor before the journal has loaded. Otherwise an entry started
  // in the meantime would overwrite the draft.
  const opened = state.editor;
  if (opened) {
    render();
    if (opened.status === undefined) focusEditor(opened.cursor); // a share, ready for a note
  }
  await showRecent();
  for (const item of state.outbox) ensureDay(item.date);
  render();
  if (state.editor) {
    const form = document.querySelector(".editor");
    if (state.editor.mode === "new" || !form) scrollToBottom();
    else form.scrollIntoView({ block: "center" });
  }
  flushOutbox(true);
  loadMonths();
  if (restored && state.editor === restored) autosave();
}

$("add-entry").addEventListener("click", () => openNew(false));
$("add-todo").addEventListener("click", () => openNew(true));
$("view-toggle").addEventListener("click", () => (state.view === "journal" ? showTodos() : showJournal()));
$("sync-status").addEventListener("click", syncStatusTapped);
$("conflict-icon").addEventListener("click", showConflicts);
$("month-picker").addEventListener("change", (e) => {
  const month = e.target.value;
  e.target.value = "";
  e.target.blur();
  if (month) jumpToMonth(month);
});
window.addEventListener("online", () => {
  flushOutbox(true);
  retryEditor();
  resume();
});
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState !== "visible") {
    autosave(); // often the last sign before a phone closes the app
    return;
  }
  flushOutbox(true);
  retryEditor();
  refreshConflicts();
  resume();
});
window.addEventListener("pagehide", autosave);
setInterval(renderSyncStatus, 2000); // lets "✓ Saved" settle to "✓ All saved"
new ResizeObserver(([item]) => {
  // Scrolling to a day or the editor clears the sticky top bar, however tall
  // the conflict banner makes it.
  document.documentElement.style.setProperty("--top-h", `${item.target.offsetHeight}px`);
}).observe(document.querySelector(".top"));
watchKeyboard();
observer.observe($("top-sentinel"));
observer.observe($("bottom-sentinel"));
start();
navigator.serviceWorker?.register("/sw.js").catch(() => {}); // only exists over HTTPS or on localhost
