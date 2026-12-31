// Every animation in the app. All of them do nothing when the visitor prefers less motion.
import { animate, stagger } from "../vendor/motion.js";

const calm = matchMedia("(prefers-reduced-motion: reduce)");
const ease = [0.2, 0.8, 0.2, 1];

/** Rows rise into place one after another. */
export function enter(elements) {
  const list = [...elements].slice(0, 16);
  if (calm.matches || !list.length) return;
  animate(list, { opacity: [0, 1], y: [10, 0] }, { duration: 0.5, ease, delay: stagger(0.045) })
    // A leftover transform would trap the row's stretched link.
    .then(() => list.forEach((el) => el.style.removeProperty("transform")));
}

export function rise(element) {
  if (!calm.matches) animate(element, { opacity: [0, 1], y: [8, 0] }, { duration: 0.35, ease });
}

/** Open or close a panel by height. */
export async function reveal(element, open) {
  if (calm.matches) {
    element.hidden = !open;
    return;
  }
  element.hidden = false;
  const full = element.scrollHeight;
  const frames = open
    ? { height: [0, full], opacity: [0, 1] }
    : { height: [full, 0], opacity: [1, 0] };
  await animate(element, frames, { duration: open ? 0.4 : 0.28, ease });
  element.style.height = "";
  element.style.opacity = "";
  element.hidden = !open;
}

/** Count from one number to the next. */
export function count(element, from, to) {
  const write = (value) => { element.textContent = Math.round(value).toLocaleString("en-US"); };
  if (calm.matches || from === to) return write(to);
  animate(from, to, { duration: 0.7, ease, onUpdate: write });
}

export function openDialog(dialog) {
  dialog.showModal();
  if (calm.matches) return;
  const sheet = dialog.classList.contains("sheet");
  animate(dialog, sheet ? { x: ["100%", "0%"] } : { opacity: [0, 1], y: [14, 0], scale: [0.98, 1] }, { duration: 0.4, ease });
}

export async function closeDialog(dialog) {
  if (!dialog.open) return;
  if (!calm.matches) {
    const sheet = dialog.classList.contains("sheet");
    await animate(dialog, sheet ? { x: ["0%", "100%"] } : { opacity: [1, 0], y: [0, 10] }, { duration: 0.22, ease });
  }
  dialog.close();
}

export async function toast(element) {
  if (!calm.matches) animate(element, { opacity: [0, 1], y: [16, 0] }, { duration: 0.35, ease });
  await new Promise((done) => setTimeout(done, 4000));
  if (!calm.matches) await animate(element, { opacity: 0, y: 10 }, { duration: 0.25 });
  element.remove();
}
