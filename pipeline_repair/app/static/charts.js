// Графики на HTML и CSS. У каждого есть подсказка при наведении, а точные числа повторены в таблице.
import { html, number, percent } from "./util.js";

export const CONTEXT = [
  ["rules", "Инструкция", "--s1"], ["log", "Лог ошибки", "--s2"], ["report", "Отчёт проверки", "--s3"],
  ["schema", "Сравнение схем", "--s4"], ["code", "Код", "--s5"], ["memory", "Память", "--s6"],
  ["output", "Ответ модели", "--s7"], ["free", "Свободно", "--free"],
];
export const SHARES = [["model", "Модель", "--s1"], ["wait", "Сеть и накладные", "--s2"], ["verify", "Проверка правки", "--s3"], ["other", "Остальное", "--s4"]];
export const STAGES = { policy: "Разрешённые файлы", apply: "Правка подходит к коду", lint: "Линтер", prepare: "Копия данных", run: "Запуск", tests: "Тесты", checks: "Статистика" };
export const OUTCOMES = {
  applied: ["Применена", "ok"], proposed: ["Ждёт решения", "running"], rejected: ["Отклонена человеком", ""], rolled_back: ["Откатили", "anomaly"],
  escalated: ["Агент позвал человека", "anomaly"], gave_up: ["Кончились попытки", "anomaly"], cancelled: ["Остановлена", ""], cancelling: ["Останавливается", ""],
  error: ["Сбой агента", "failed"], starting: ["Начинается", "running"], working: ["Агент работает", "running"],
};

export const legend = (items) => html`<div class="legend">${items.map(([, title, color]) => html`<span><i style="background:var(${color})"></i>${title}</span>`)}</div>`;

/** Полоса из частей: values по ключам items, подпись справа. */
export const stacked = (rows, items, unit) => html`<div class="bars">${rows.map(({ name, values, note }) => {
  const total = items.reduce((sum, [key]) => sum + (values?.[key] ?? 0), 0);
  return html`<div class="bar-row"><span>${name}</span>${total
    ? html`<div class="bar">${items.filter(([key]) => values[key] > 0).map(([key, title, color]) => html`<i tabindex="0" style="flex:${values[key] / total};background:var(${color})" data-tip="${title}: ${unit(values[key], values[key] / total)}"></i>`)}</div>`
    : html`<span class="soft">нет данных</span>`}<span class="num soft">${note}</span></div>`;
})}</div>`;

/** Каждая точка это одно измерение, черта это медиана. */
export const strips = (rows, unit) => {
  const top = Math.max(...rows.flatMap((r) => r.data.values), 0) * 1.05 || 1;
  return html`<div class="bars">${rows.map(({ name, data }) => html`<div class="bar-row"><span>${name}</span>
    <div class="strip">${data.values.map((v) => html`<i style="left:${(v / top) * 100}%" data-tip="${name}: ${number(v, 2)} ${unit}"></i>`)}
    ${data.p50 !== null ? html`<b style="left:${(data.p50 / top) * 100}%" data-tip="медиана ${number(data.p50, 2)} ${unit}"></b>` : ""}</div>
    <span class="num">${number(data.p50, 1)} ${unit}</span></div>`)}</div>`;
};

/** Доля с 95% интервалом: на малой выборке интервал важнее самой доли. */
export const intervals = (rows) => html`<div class="bars">${rows.map(({ name, data: [done, total, low, high] }) => html`<div class="bar-row"><span>${name}</span>
  <div class="interval" data-tip="${total ? `${percent(done / total)}, 95% интервал ${percent(low)}–${percent(high)}` : "нет данных"}">${total ? html`<i style="width:${(done / total) * 100}%"></i><b style="left:${low * 100}%;width:${(high - low) * 100}%"></b>` : ""}</div>
  <span class="num">${total ? `${done} из ${total}` : "нет"}</span></div>`)}</div>`;

/** Все числа одной или нескольких моделей. Набор тот же, что в отчётах экспериментов. */
export function numbersTable(models) {
  const pair = (d, digits, unit) => (d.p50 === null ? "нет данных" : `${number(d.p50, digits)} / ${number(d.p95, digits)} ${unit}`);
  const gb = (h) => (h?.model_bytes ? `${number(h.model_bytes / 1e9, 1)} ГБ` : "нет данных");
  const rows = [
    ["Запросов к модели", (m) => number(m.calls)],
    ["Попыток на поломку, среднее", (m) => number(m.attempts, 1)],
    ["Повторов прошлой правки", (m) => number(m.repeats)],
    ["Ответов не по формату", (m) => `${m.invalid} из ${m.calls}`],
    ["До первого токена (TTFT), p50 / p95", (m) => pair(m.ttft, 2, "с")],
    ["На один токен (TPOT), p50 / p95", (m) => pair(m.tpot, 0, "мс")],
    ["Один запрос, p50 / p95", (m) => pair(m.call, 1, "с")],
    ["Сеть и накладные в запросе, p50 / p95", (m) => pair(m.wait, 2, "с")],
    ["Починка целиком, p50 / p95", (m) => pair(m.total, 1, "с")],
    ["Токены на входе", (m) => number(m.tokens_in)],
    ["Токены на выходе", (m) => number(m.tokens_out)],
    ["Размер контекста", (m) => number(m.num_ctx)],
    ["Контекст занят, максимум", (m) => percent(m.context_max)],
    ["Память модели", (m) => gb(m.hardware)],
    ["Модель на видеокарте", (m) => (m.hardware?.model_bytes ? percent(m.hardware.model_vram_bytes / m.hardware.model_bytes) : "нет данных")],
    ["Видеокарта", (m) => m.hardware?.gpu?.split(",")[0] ?? "нет данных"],
    ["Прогрев модели", (m) => (m.hardware?.warm_up_ms ? `${number(m.hardware.warm_up_ms / 1000, 1)} с` : "нет данных")],
    ...Object.entries(STAGES).map(([key, title]) => [`Проверка: ${title.toLowerCase()}, среднее`, (m) => (m.stages[key] === undefined ? "не было" : `${number(m.stages[key])} мс`)]),
  ];
  return html`<div class="scroll"><table class="data"><thead><tr><th>Показатель</th>${models.map((m) => html`<th class="r">${m.name}</th>`)}</tr></thead>
    <tbody>${rows.map(([title, value]) => html`<tr><td>${title}</td>${models.map((m) => html`<td class="r">${value(m)}</td>`)}</tr>`)}</tbody></table></div>`;
}

export const contextTable = (models) => html`<div class="scroll"><table class="data"><thead><tr><th>Часть контекста, токенов на запрос</th>${models.map((m) => html`<th class="r">${m.name}</th>`)}</tr></thead>
  <tbody>${CONTEXT.map(([key, title]) => html`<tr><td>${title}</td>${models.map((m) => html`<td class="r">${m.context ? `${number(m.context[key])} (${percent(m.context[key] / m.num_ctx, 1)})` : "нет данных"}</td>`)}</tr>`)}</tbody></table></div>`;

const tip = document.getElementById("tip");
const place = (e) => {
  const target = e.target.closest?.("[data-tip]");
  tip.classList.toggle("on", Boolean(target));
  if (!target) return;
  tip.textContent = target.dataset.tip;
  const box = target.getBoundingClientRect();
  const x = e.clientX || box.left + box.width / 2;
  tip.style.left = `${Math.min(x + 12, innerWidth - tip.offsetWidth - 8)}px`;
  tip.style.top = `${Math.max(8, box.top - tip.offsetHeight - 8)}px`;
};
document.addEventListener("pointermove", place);
document.addEventListener("focusin", place);
