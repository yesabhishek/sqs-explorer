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
