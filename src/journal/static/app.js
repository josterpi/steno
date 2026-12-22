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
  draft: null,       // {id, date, template} while composing
  saving: false,
};

// --- Dates -----------------------------------------------------------------

function localDate(d) {
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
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

// --- Rendering -------------------------------------------------------------

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

const TIMESTAMP_LINE = /^\[\d{4}-\d{2}-\d{2} \w{3} (\d{1,2}:\d{2})\]$/;
const TAGS = /\s+(:[\w@#%:]+:)\s*$/;

function renderEntry(entry) {
  const lines = entry.text.replace(/\n$/, "").split("\n");
  let title = lines[0].replace(/^\*\*\* /, "");
  let body = lines.slice(1);

  const article = el("article", "entry");
  const heading = el("h3", "entry-heading");

  const time = body.length && body[0].match(TIMESTAMP_LINE);
  if (time) {
    heading.append(el("span", "entry-time", time[1]));
    body = body.slice(1);
  }
  const keyword = title.match(/^(TODO|DONE)(?=\s|$)\s*/);
  if (keyword) {
    heading.append(el("span", `keyword ${keyword[1]}`, keyword[1]));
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

function renderDay(day) {
  const section = el("section", "day");
  section.dataset.key = day.key;
  if (state.open.has(day.key)) section.classList.add("open");
  if (day.key === state.today) section.classList.add("today");

  const header = el("button", "day-header");
  header.type = "button";
  header.setAttribute("aria-expanded", state.open.has(day.key));
  header.append(el("span", "day-title", dayTitle(day.key)));
  const n = day.entries.length;
  header.append(el("span", "day-count", n === 1 ? "1 entry" : `${n} entries`));
  header.addEventListener("click", () => toggleDay(day.key));

  const body = el("div", "day-body");
  if (day.pre_text.trim()) body.append(el("pre", "pre-text", day.pre_text.replace(/\n$/, "")));
  for (const entry of day.entries) body.append(renderEntry(entry));
  if (!n && !day.pre_text.trim()) body.append(el("p", "empty", "Nothing yet today."));

  section.append(header, body);
  return section;
}

function render() {
  $("days").replaceChildren(...state.days.map(renderDay));
}

function toggleDay(key) {
  if (state.open.has(key)) state.open.delete(key);
  else state.open.add(key);
  const section = document.querySelector(`.day[data-key="${key}"]`);
  section.classList.toggle("open", state.open.has(key));
  section.querySelector(".day-header").setAttribute("aria-expanded", state.open.has(key));
}

function scrollToBottom() {
  window.scrollTo(0, document.documentElement.scrollHeight);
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

// --- New entry -------------------------------------------------------------

function setStatus(text, bad = false) {
  for (const id of ["composer-status", "bar-status"]) {
    $(id).textContent = text;
    $(id).classList.toggle("bad", bad);
  }
}

function openComposer() {
  const textarea = $("composer-text");
  if (!state.draft) {
    const now = new Date();
    const template = `*** \n${orgTimestamp(now)}\n`;
    state.draft = { id: newId(), date: localDate(now), template };
    textarea.value = template;
    setStatus("");
  }
  $("composer").hidden = false;
  document.body.classList.add("composing");
  // Focus inside the tap handler, so phones open the keyboard.
  textarea.focus();
  if (textarea.value === state.draft.template) textarea.setSelectionRange(4, 4);
  $("composer").scrollIntoView({ block: "end" });
}

function closeComposer() {
  state.draft = null;
  $("composer").hidden = true;
  $("composer-text").value = "";
  document.body.classList.remove("composing");
}

function cancelComposer() {
  const text = $("composer-text").value;
  if (state.draft && text !== state.draft.template && !confirm("Discard this entry?")) return;
  closeComposer();
  setStatus("");
}

async function saveEntry(event) {
  event.preventDefault();
  if (!state.draft || state.saving) return;
  const draft = state.draft;
  state.saving = true;
  $("composer-save").disabled = true;
  setStatus("Saving…");
  try {
    const response = await fetch("/api/entries", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id: draft.id, date: draft.date, text: $("composer-text").value }),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const retryable = response.status >= 500;
      const reason = data.error ? `Not saved: ${data.error}` : `Not saved (HTTP ${response.status}).`;
      setStatus(reason + (retryable ? " Tap Save to try again." : ""), true);
      return;
    }
    replaceDay(data.day);
    closeComposer();
    setStatus("Saved");
    setTimeout(() => { if (!state.draft && $("bar-status").textContent === "Saved") setStatus(""); }, 3000);
    scrollToBottom();
  } catch {
    setStatus("Not saved: no connection. Tap Save to try again.", true);
  } finally {
    state.saving = false;
    $("composer-save").disabled = false;
  }
}

function replaceDay(day) {
  const i = state.days.findIndex((d) => d.key === day.key);
  if (i >= 0) state.days[i] = day;
  else {
    state.days.push(day);
    state.days.sort((a, b) => (a.key < b.key ? -1 : 1));
  }
  state.open.add(day.key);
  render();
}

// --- Start -----------------------------------------------------------------

$("add-entry").addEventListener("click", openComposer);
$("composer-cancel").addEventListener("click", cancelComposer);
$("composer").addEventListener("submit", saveEntry);
load();
