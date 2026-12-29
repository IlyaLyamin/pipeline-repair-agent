// Общие мелочи: безопасные шаблоны, запросы к серверу, форматы чисел.

class Raw { constructor(text) { this.text = text; } toString() { return this.text; } }
const escape = (v) => String(v).replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const show = (v) =>
  v instanceof Raw ? v.text : Array.isArray(v) ? v.map(show).join("") : v === null || v === undefined || v === false ? "" : escape(v);
/** Шаблон, который сам экранирует всё, кроме вложенных html`...`. */
export const html = (parts, ...values) => new Raw(parts.reduce((all, part, i) => all + show(values[i - 1]) + part));

const draw = (path) => new Raw(`<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${path}</svg>`);
export const icon = {
  ok: draw('<path d="M5 13l4.5 4.5L19 7"/>'),
  failed: draw('<path d="M6 6l12 12M18 6L6 18"/>'),
  anomaly: draw('<path d="M12 5v9M12 19v.01"/>'),
  running: draw('<path d="M12 3a9 9 0 1 0 9 9"/>'),
  waiting: draw('<path d="M12 12v.01"/>'),
  play: draw('<path d="M7 5l12 7-12 7z" fill="currentColor"/>'),
  wrench: draw('<path d="M14.5 6.5a4.5 4.5 0 0 0-6 5.8L3 17.8 6.2 21l5.5-5.5a4.5 4.5 0 0 0 5.8-6L14.6 12 12 9.4z"/>'),
  plus: draw('<path d="M12 5v14M5 12h14"/>'),
  chart: draw('<path d="M5 20V10M12 20V4M19 20v-7"/>'),
  chip: draw('<rect x="6" y="6" width="12" height="12" rx="2"/><path d="M9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4"/>'),
  theme: draw('<circle cx="12" cy="12" r="8"/><path d="M12 4a8 8 0 0 1 0 16z" fill="currentColor"/>'),
  up: draw('<path d="M6 15l6-6 6 6"/>'),
  down: draw('<path d="M6 9l6 6 6-6"/>'),
  code: draw('<path d="M9 7l-5 5 5 5M15 7l5 5-5 5"/>'),
  close: draw('<path d="M6 6l12 12M18 6L6 18"/>'),
};
export const dot = (status) => {
  const kind = { stopped: "failed", skipped: "waiting" }[status] ?? status ?? "waiting";
  return html`<span class="dot ${kind}">${icon[kind] ?? icon.waiting}</span>`;
};

export async function api(method, path, body) {
  let response;
  try {
    response = await fetch(`/api/${path}`, { method, headers: { "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });
  } catch {
    throw new Error("Приложение не отвечает. Проверьте, что окно с сервером открыто.");
  }
  const data = await response.json();
  if (!response.ok) throw new Error(data.error);
  return data;
}
export const get = (path) => api("GET", path);

let hide;
export function toast(text) {
  const box = document.getElementById("toast");
  box.textContent = text;
  box.classList.add("on");
  clearTimeout(hide);
  hide = setTimeout(() => box.classList.remove("on"), 5000);
}

export const number = (v, digits = 0) => (v === null || v === undefined ? "нет данных" : v.toLocaleString("ru-RU", { maximumFractionDigits: digits, minimumFractionDigits: 0 }));
export const seconds = (ms) => (ms === null || ms === undefined ? "" : ms < 1000 ? `${Math.round(ms)} мс` : ms < 90000 ? `${number(ms / 1000, 1)} с` : `${number(ms / 60000, 1)} мин`);
export const percent = (share, digits = 0) => (share === null || share === undefined ? "нет данных" : `${number(share * 100, digits)}%`);
export const plural = (n, one, few, many) => {
  const tens = Math.abs(n) % 100, last = tens % 10;
  return `${number(n)} ${tens > 10 && tens < 20 ? many : last === 1 ? one : last > 1 && last < 5 ? few : many}`;
};
export const moment = (iso) => {
  const date = new Date(iso);
  const time = date.toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
  return date.toDateString() === new Date().toDateString() ? `сегодня, ${time}` : `${date.toLocaleDateString("ru-RU", { day: "numeric", month: "long" })}, ${time}`;
};

const opened = new Map();
/** Раскрывающийся блок, который помнит своё состояние между обновлениями страницы. */
export const fold = (key, title, body, open = false) =>
  html`<details data-key="${key}" ${(opened.get(key) ?? open) ? html`open` : ""}><summary>${title}</summary><div>${body}</div></details>`;
document.addEventListener("toggle", (e) => e.target.dataset?.key && opened.set(e.target.dataset.key, e.target.open), true);
