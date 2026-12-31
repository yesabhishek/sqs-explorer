import { Idiomorph } from "../vendor/idiomorph.js";
import * as motion from "./motion.js";

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const OFFLINE = "Can’t reach SQS Explorer. Check that it’s still running.";

// Talking to the server ----------------------------------------------------------------

async function post(url, data = new FormData()) {
  const headers = { "X-CSRFToken": $('meta[name="csrf"]').content };
  let reply;
  try {
    reply = await fetch(url, { method: "POST", body: data, headers });
  } catch {
    throw new Error(OFFLINE);
  }
  const isJson = reply.headers.get("content-type")?.includes("json");
  const answer = isJson ? await reply.json() : await reply.text();
  if (!reply.ok) throw new Error(isJson ? answer.error : "Something went wrong. Reload the page and try again.");
  return answer;
}

function say(message) {
  const toast = document.createElement("div");
  toast.className = "toast";
  toast.textContent = message;
  $(".toasts").append(toast);
  motion.toast(toast);
}

/** A yes or no question. Resolves to true when they say yes. */
function ask(title, detail, yes) {
  const dialog = document.createElement("dialog");
  dialog.className = "modal";
  dialog.setAttribute("aria-label", title);
  dialog.innerHTML = '<form method="dialog"><h2></h2><p></p><div class="modal-foot"><button class="ghost" type="button" autofocus>Cancel</button><button class="primary danger-button" type="button"></button></div></form>';
  $("h2", dialog).textContent = title;
  $("p", dialog).textContent = detail;
  const [no, go] = $$("button", dialog);
  go.textContent = yes;
  document.body.append(dialog);
  return new Promise((answer) => {
    const finish = async (value) => {
      answer(value);
      await motion.closeDialog(dialog);
      dialog.remove();
    };
    no.addEventListener("click", () => finish(false));
    go.addEventListener("click", () => finish(true));
    dialog.addEventListener("cancel", (event) => { event.preventDefault(); finish(false); });
    motion.openDialog(dialog);
  });
}

// Times: the server sends UTC, people read their own clock ------------------------------

const clock = new Intl.DateTimeFormat([], { hour: "2-digit", minute: "2-digit" });
const exact = new Intl.DateTimeFormat([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
const day = new Intl.DateTimeFormat([], { month: "short", day: "numeric" });

function ago(date) {
  const seconds = Math.max(0, Math.round((Date.now() - date) / 1000));
  for (const [size, word] of [[86400, "day"], [3600, "hour"], [60, "minute"], [1, "second"]]) {
    const value = Math.floor(seconds / size);
    if (value) return `${value} ${word}${value === 1 ? "" : "s"} ago`;
  }
  return "just now";
}

function localTimes(root) {
  const now = new Date();
  for (const element of $$("time[data-time]", root)) {
    const date = new Date(element.dateTime);
    const kind = element.dataset.time;
    const today = date.toDateString() === now.toDateString();
    const yesterday = date.toDateString() === new Date(now - 864e5).toDateString();
    const prefix = today ? "" : yesterday ? "Yesterday " : `${day.format(date)} `;
    element.textContent = kind === "ago" ? ago(date) : prefix + (kind === "exact" ? exact : clock).format(date);
  }
}

// The live part of the page ------------------------------------------------------------

const live = $("[data-live]");
let updatedAt = Date.now();
let refreshing = null;

function refresh() {
  refreshing ??= load().finally(() => { refreshing = null; });
  return refreshing;
}

async function load() {
  let reply;
  try {
    reply = await fetch(location.pathname, { headers: { "X-Live": "1" } });
  } catch {
    for (const element of $$("[data-updated]")) element.textContent = "Offline. Trying again";
    return;
  }
  if (reply.status === 401) return location.assign("/connect/");
  if (!reply.ok) return;
  const first = Boolean($(".skeleton", live));
  const next = live.cloneNode(false);
  next.innerHTML = await reply.text();
  const broken = Boolean($(".block-error", next));
  // One failed refresh shouldn't wipe out numbers that are still useful.
  if (broken && !first && !$(".block-error", live)) {
    say($(".lead", next).textContent);
    return;
  }
  localTimes(next);
  const before = new Map($$("[data-count]", live).map((el, i) => [i, Number(el.dataset.count)]));
  Idiomorph.morph(live, next, {
    morphStyle: "innerHTML",
    ignoreActiveValue: true,
    callbacks: { beforeNodeMorphed: keep, beforeAttributeUpdated: (name, node) => name !== "aria-expanded" && !(name === "hidden" && node.matches(".reveal, [data-item], [data-nothing]")) },
  });
  if (!first) {
    $$("[data-count]", live).forEach((el, i) => {
      if (before.has(i)) motion.count(el, before.get(i), Number(el.dataset.count));
    });
  }
  updatedAt = Date.now();
  settle(first);
}

/** Things the visitor opened or typed stay as they are. */
function keep(node) {
  return !(node instanceof Element && node.matches("[data-keep], .tools"));
}

function settle(first) {
  filter();
  if (first) {
    motion.enter($$(".enter:not([hidden])", live));
    const worst = $("[data-open-first]", live);
    if (worst) toggleLane(worst);
  } else {
    for (const button of $$('[data-lane][aria-expanded="true"]', live)) loadLane(button);
  }
}

// Flow lanes ---------------------------------------------------------------------------

const detailOf = (button) => document.getElementById(button.getAttribute("aria-controls"));

async function loadLane(button) {
  const detail = detailOf(button);
  try {
    const reply = await fetch(button.dataset.lane);
    if (!reply.ok) return;
    const next = document.createElement("div");
    next.innerHTML = await reply.text();
    localTimes(next);
    Idiomorph.morph(detail, next, { morphStyle: "innerHTML", callbacks: { beforeNodeMorphed: (node) => !(node instanceof Element && node.matches(".cross, .tip")) } });
  } catch {
    if (!detail.childElementCount) say(OFFLINE);
  }
}

async function toggleLane(button) {
  const open = button.getAttribute("aria-expanded") !== "true";
  button.setAttribute("aria-expanded", open);
  if (open) await loadLane(button);
  if (button.getAttribute("aria-expanded") === String(open)) motion.reveal(detailOf(button), open);
}

function hoverChart(chart, event) {
  const points = chart.dataset.points.split(";").filter(Boolean).map((point) => point.split(","));
  const box = chart.getBoundingClientRect();
  const share = Math.min(1, Math.max(0, (event.clientX - box.left) / box.width));
  const index = Math.round(share * (points.length - 1));
  const [time, arriving, finished] = points[index];
  const at = (index / (points.length - 1)) * box.width;
  const [cross, tip] = [$(".cross", chart), $(".tip", chart)];
  cross.hidden = tip.hidden = false;
  cross.style.left = `${at}px`;
  tip.style.left = `${at > box.width / 2 ? at - 168 : at + 10}px`;
  tip.textContent = `${clock.format(new Date(time))}\n${arriving} arriving\n${finished} finished`;
}

document.addEventListener("pointermove", (event) => {
  const chart = event.target.closest?.(".chart");
  if (chart) hoverChart(chart, event);
});
document.addEventListener("pointerout", (event) => {
  const chart = event.target.closest?.(".chart");
  if (chart && !chart.contains(event.relatedTarget)) for (const el of $$(".cross, .tip", chart)) el.hidden = true;
});

// Search and filter --------------------------------------------------------------------

let kind = "";

function filter() {
  const input = $("[data-search]");
  if (!input) return;
  const query = input.value.trim().toLowerCase();
  let shown = 0;
  const items = $$("[data-item]");
  for (const item of items) {
    const text = `${item.dataset.text} ${item.textContent}`.toLowerCase();
    item.hidden = !(text.includes(query) && (!kind || item.dataset.kind === kind));
    if (!item.hidden) shown += 1;
  }
  const nothing = $("[data-nothing]");
  if (nothing) nothing.hidden = shown > 0 || !items.length;
}

function pickFilter(button) {
  const group = button.parentElement;
  const buttons = $$("button", group);
  kind = button.dataset.filter;
  for (const other of buttons) other.setAttribute("aria-pressed", other === button);
  $(".thumb", group).className = `thumb at-${buttons.indexOf(button)}`;
  filter();
}

// Looking at messages ------------------------------------------------------------------

const seen = new Set();

async function look(button) {
  const note = $("[data-look-note]");
  const careful = "careful" in button.dataset || "spent" in button.dataset;
  if (careful && !(await ask("Look anyway?", "Messages on their last try are set aside as failed after this, and your app won’t get them.", "Look anyway"))) return;
  const label = button.textContent;
  button.disabled = true;
  button.textContent = "Looking…";
  const data = new FormData();
  for (const id of seen) data.append("seen", id);
  try {
    const holder = document.createElement("div");
    holder.innerHTML = await post(button.dataset.look, data);
    localTimes(holder);
    const buttons = $$(".message", holder);
    const empty = $("[data-no-messages]");
    empty.hidden = buttons.length > 0;
    empty.textContent = seen.size
      ? "That’s all we could find. The rest may be with your app right now."
      : "Nothing to look at. The queue is empty, or your app has the messages right now.";
    for (const item of buttons) {
      seen.add(item.dataset.message);
      $("[data-list]").append(item);
    }
    $("[data-details]").append(...$$(".detail", holder));
    $(".split").hidden = seen.size === 0;
    motion.enter(buttons);
    if (buttons.length) showMessage(buttons[0]);
    const spent = Number($("[data-spent]", holder).dataset.spent);
    if (spent) {
      note.classList.add("warn");
      note.textContent = `${spent === 1 ? "1 of these is" : `${spent} of these are`} on the last try. Looking again would set ${spent === 1 ? "it" : "them"} aside as failed.`;
    }
    if (spent) button.dataset.spent = "";
    button.textContent = spent ? "Look again anyway" : seen.size ? "Look at 10 more" : label;
    refresh();
  } catch (error) {
    say(error.message);
    button.textContent = label;
  }
  button.disabled = false;
}

function showMessage(button) {
  for (const other of $$(".message")) other.setAttribute("aria-pressed", other === button);
  for (const detail of $$(".detail")) detail.hidden = detail.dataset.detail !== button.dataset.message;
  const detail = document.getElementById(`d-${button.dataset.message}`);
  motion.rise(detail);
  // On a phone the message opens below the list, out of sight.
  if (matchMedia("(max-width: 760px)").matches && document.activeElement === button) detail.scrollIntoView({ behavior: "smooth", block: "start" });
}

async function deleteMessage(button) {
  if (!(await ask("Delete this message?", "It’s gone for good, and your app won’t get it.", "Delete message"))) return;
  const data = new FormData();
  data.append("receipt", button.dataset.receipt);
  data.append("id", button.dataset.id);
  button.disabled = true;
  try {
    await post(button.dataset.delete, data);
    const row = document.getElementById(`m-${button.dataset.id}`);
    const next = row.nextElementSibling ?? row.previousElementSibling;
    row.remove();
    document.getElementById(`d-${button.dataset.id}`).remove();
    if (next) showMessage(next);
    else $(".split").hidden = true;
    say("Message deleted.");
    refresh();
  } catch (error) {
    say(error.message);
    button.disabled = false;
  }
}
