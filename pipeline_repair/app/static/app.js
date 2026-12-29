// Страницы и действия. Адрес страницы лежит после #, состояние берём с сервера.
import { CONTEXT, OUTCOMES, SHARES, contextTable, intervals, legend, numbersTable, stacked, strips } from "./charts.js";
import { STATUS, change, runView } from "./run.js";
import { blank, form, inspect, setField } from "./settings.js";
import { api, dot, get, html, icon, moment, number, percent, plural, seconds, toast } from "./util.js";

const page = document.getElementById("page"), side = document.getElementById("side"), dialog = document.getElementById("dialog");
const state = { pipelines: [], models: [], pipeline: null, run: null, database: null, draft: null, found: null, clean: "", stats: null, experiments: [], experiment: null, folder: "" };
const route = () => {
  const [kind = "", id, tab = "tasks", run] = location.hash.replace(/^#\/?/, "").split("/").map(decodeURIComponent);
  return { kind, id, tab, run };
};
const redrawOnly = new WeakMap();
function put(node, view) {
  const text = String(view);
  if (redrawOnly.get(node) === text) return;
  // Перерисовка не должна сбивать фокус и раскрытые блоки.
  const active = node.contains(document.activeElement) ? document.activeElement : null;
  const same = active && (active.id ? `#${CSS.escape(active.id)}` : Object.entries(active.dataset).map(([k, v]) => `[data-${k.replace(/[A-Z]/g, (c) => `-${c.toLowerCase()}`)}="${CSS.escape(v)}"]`).join(""));
  const open = [...node.querySelectorAll("details[open]")].map((d) => d.dataset.key);
  const shut = [...node.querySelectorAll("details:not([open])")].map((d) => d.dataset.key);
  node.innerHTML = text;
  redrawOnly.set(node, text);
  node.querySelectorAll("details").forEach((d) => { if (open.includes(d.dataset.key)) d.open = true; else if (shut.includes(d.dataset.key)) d.open = false; });
  if (same) node.querySelector(same)?.focus({ preventScroll: true });
}

// Боковая панель

function drawSide() {
  const { kind, id } = route();
  const current = (yes) => (yes ? html`aria-current="page"` : "");
  put(side, html`<div class="brand"><img src="icon.svg" alt="">Pipeline Repair</div>
    ${state.pipelines.length ? html`<div class="side-title">Пайплайны</div>` : ""}
    ${state.pipelines.map((p) => html`<a class="nav" href="#/p/${p.id}" ${current(kind === "p" && id === p.id)}>${dot(p.busy ? "running" : p.last?.status)}<span>${p.name}</span></a>`)}
    <a class="nav add" href="#/new" ${current(kind === "new")}>${icon.plus}<span>Добавить папку</span></a>
    <a class="nav push" href="#/stats" ${current(kind === "stats")}>${icon.chart}<span>Статистика</span></a>
    <a class="nav" href="#/models" ${current(kind === "models")}>${icon.chip}<span>Модели</span></a>
    <button class="nav" data-act="theme">${icon.theme}<span>Сменить тему</span></button>`);
}

// Страница пайплайна

const TABS = [["tasks", "Задачи"], ["history", "История"], ["database", "База"], ["settings", "Настройки"]];
const NOTE = { offline: "нет связи", absent: "не скачана", checking: "проверяю" };

function header(p, tab) {
  const s = p.settings;
  return html`<div class="head"><div><h1>${s.name}</h1><p class="soft small mono path">${s.folder}</p>${p.schedule.next ? html`<p class="small" style="margin-top:4px">Следующий запуск: ${moment(p.schedule.next)}</p>` : ""}</div>
    <div class="row" style="align-items:flex-end"><label class="model"><span class="soft small">Модель агента</span><select id="model" data-act="model">${state.models.map((m) => html`<option value="${m.key}" ${m.key === s.agent.model ? html`selected` : ""}>${m.title}${NOTE[m.status] ? `, ${NOTE[m.status]}` : ""}</option>`)}</select></label>
      <button class="btn primary" data-act="run" ${p.busy ? html`disabled` : ""}>${icon.play}Запустить всё</button></div></div>
    <nav class="tabs">${TABS.map(([key, title]) => html`<a href="#/p/${p.id}/${key}" ${key === tab ? html`aria-current="page"` : ""}>${title}</a>`)}</nav>`;
}

function flow(p) {
  const s = p.settings, chain = s.mode === "chain";
  const running = p.busy === "идёт запуск" && state.run?.status === "running" ? state.run : null;
  return html`<div class="flow ${chain ? "chain" : ""}" style="--count:${s.tasks.length}">${s.tasks.map((t) => {
    const shown = running?.tasks.find((x) => x.file === t.file) ?? (chain ? p.runs[0]?.tasks.find((x) => x.file === t.file) : null) ?? p.latest[t.file];
    // Отдельный скрипт мог пройти без ошибки, но испортить данные.
    const status = !chain && shown?.status === "ok" && p.latest[t.file]?.result === "anomaly" ? "anomaly" : shown?.status;
    const words = { ok: "прошёл", failed: "упал", running: "работает", waiting: "ждёт", skipped: "не запускался", anomaly: "данные отклонились" }[status] ?? "ещё не запускали";
    return html`<article class="task ${status ?? ""}"><div class="row" style="flex-wrap:nowrap;align-items:flex-start">${dot(status)}<div style="min-width:0"><div class="task-name">${t.title || t.file}</div><div class="mono">${t.file}</div></div></div>
      <footer><span class="soft small">${words}${shown?.ms ? `, ${seconds(shown.ms)}` : ""}</span><span class="row" style="gap:0;flex-wrap:nowrap">
        <button class="icon-btn" data-act="code" data-file="${t.file}" title="Показать код" aria-label="Показать код ${t.file}">${icon.code}</button>
        <button class="icon-btn" data-act="run" data-file="${t.file}" ${p.busy ? html`disabled` : ""} title="Запустить" aria-label="Запустить ${t.file}">${icon.play}</button></span></footer></article>`;
  })}</div>`;
}

const tasksTab = (p) => html`${p.schedule.note ? html`<p class="note">${p.schedule.note}</p>` : ""}${p.warnings.map((w) => html`<p class="note">${w}</p>`)}${flow(p)}
  ${state.run ? runView(state.run, p.settings, state.models) : html`<section class="card empty"><h2>Запусков ещё не было</h2><p>Первый удачный запуск сохранит статистику базы как норму. С ней приложение будет сравнивать все следующие.</p></section>`}`;

const historyTab = (p) => p.runs.length ? html`<section class="card scroll"><table class="data"><thead><tr><th>Когда</th><th>Итог</th><th>Скрипты</th><th>Агент</th><th class="r">Длительность</th></tr></thead><tbody>${p.runs.map((r) => html`<tr class="link" data-act="open" data-run="${r.id}">
    <td><a href="#/p/${p.id}/run/${r.id}" style="color:inherit">${moment(r.started)}</a></td><td><span class="pill ${r.status === "stopped" ? "failed" : r.status}">${STATUS[r.status]}</span></td>
    <td>${r.tasks.length === p.settings.tasks.length && r.tasks.length > 1 ? "все" : r.tasks.map((t) => p.settings.tasks.find((x) => x.file === t.file)?.title || t.file).join(", ")}${r.trigger !== "manual" ? html` <span class="soft small">${r.trigger === "schedule" ? "по расписанию" : "после правки"}</span>` : ""}</td>
    <td>${r.repair ? html`${OUTCOMES[r.repair.status][0]} <span class="soft small">${r.repair.model}</span>` : html`<span class="soft">не нужен</span>`}</td><td class="r">${seconds(r.ms)}</td></tr>`)}</tbody></table></section>`
  : html`<section class="card empty"><h2>История пуста</h2><p>Здесь появятся все запуски и решения агента.</p></section>`;

function databaseTab() {
  const d = state.database;
  if (!d) return html`<p class="soft">Читаю базу…</p>`;
  const names = [...new Set([...Object.keys(d.current ?? {}), ...Object.keys(d.norm)])];
  return html`<section class="card row between"><div><h2>${d.saved ? `Норма сохранена ${moment(d.saved)}` : "Нормы ещё нет"}</h2><p class="soft">${d.saved ? "С этими числами сверяется каждый запуск." : "Её сохранит первый удачный запуск."}</p></div>
      <button class="btn" data-act="accept" ${d.current ? "" : html`disabled`}>Сделать нормой то, что в базе сейчас</button></section>
    ${d.error ? html`<p class="note">${d.error}</p>` : ""}
    ${names.map((name) => {
      const now = d.current?.[name], norm = d.norm[name], columns = { ...norm?.columns, ...now?.columns };
      const pair = (metric, column, format) => {
        const a = norm?.[metric]?.[column], b = now?.[metric]?.[column];
        return html`<td class="r">${a === undefined ? html`<span class="soft">нет</span>` : format(a)}</td><td class="r">${b === undefined ? html`<span class="soft">нет</span>` : format(b)}</td><td class="r ${a !== undefined && b !== undefined && a !== b ? "" : "soft"}">${a === undefined || b === undefined ? "" : change(metric, a, b)}</td>`;
      };
      return html`<section class="card">${html`<details data-key="db-${name}" open><summary><span class="mono">${name}</span><span class="soft small">${now ? plural(now.row_count, "строка", "строки", "строк") : "таблицы нет в базе"}${now && norm ? `, в норме ${number(norm.row_count)} (${change("row_count", norm.row_count, now.row_count)})` : ""}</span></summary>
        <div class="scroll"><table class="data"><thead><tr><th>Колонка</th><th>Тип</th><th class="r">Пустые: норма</th><th class="r">сейчас</th><th class="r">изменение</th><th class="r">Сумма: норма</th><th class="r">сейчас</th><th class="r">изменение</th></tr></thead><tbody>${Object.entries(columns).map(([c, type]) => html`<tr><td class="mono">${c}</td><td class="soft small">${type}</td>${pair("null_share", c, (v) => percent(v, 2))}${c in (now?.sum ?? norm?.sum ?? {}) ? pair("sum", c, (v) => number(v, 2)) : html`<td class="r soft" colspan="3">не число</td>`}</tr>`)}</tbody></table></div></details>`}</section>`;
    })}`;
}

function pipelinePage({ tab }) {
  const p = state.pipeline;
  if (!p) return html`<p class="soft">Загружаю…</p>`;
  const body = {
    tasks: () => tasksTab(p), history: () => historyTab(p), database: databaseTab,
    run: () => (state.run ? html`<a class="btn quiet" href="#/p/${p.id}/history" style="justify-self:start">К истории</a>${runView(state.run, p.settings, state.models)}` : ""),
    settings: () => (state.draft && state.found ? form(state.draft, state.found, { ...state.database?.norm, ...state.database?.current }, state.models, false, JSON.stringify(state.draft) !== state.clean) : html`<p class="soft">Загружаю…</p>`),
  }[tab] ?? (() => tasksTab(p));
  return html`${header(p, tab === "run" ? "history" : tab)}${body()}`;
}

// Остальные страницы

const newPage = () => state.draft && state.found
  ? html`<h1>Новый пайплайн</h1>${state.found.scripts.length ? form(state.draft, state.found, {}, state.models, true, true) : html`<p class="note">В этой папке нет скриптов Python.</p>`}`
  : html`<h1>Новый пайплайн</h1><section class="card stack"><label class="field"><span>Папка со скриптами</span><span class="row" style="flex-wrap:nowrap"><input type="text" id="folder" value="${state.folder}" placeholder="C:\\work\\scripts" spellcheck="false"><button class="btn" data-act="pick-folder">Выбрать</button></span></label>
      <p class="soft">Приложение найдёт скрипты, базу и тесты само. Дальше останется проверить настройки, это нужно один раз.</p><div><button class="btn primary" data-act="inspect">Продолжить</button></div></section>`;

const welcome = () => html`<section class="card empty" style="margin-top:8vh"><h1>Добавьте первую папку со скриптами</h1><p>Приложение запустит их, сверит данные с нормой и позовёт агента, если что-то сломается.</p>
  <div class="row"><a class="btn primary" href="#/new">Выбрать папку</a><button class="btn" data-act="examples">Добавить примеры</button></div></section>`;

const modelsPage = () => html`<h1>Модели</h1><section class="card stack"><p class="soft">Адрес нужен только для Ollama на другом компьютере. Для сервера сначала откройте SSH-туннель.</p>
  <div class="scroll"><table class="data"><thead><tr><th>Название</th><th>Имя в Ollama</th><th>Адрес</th><th>Состояние</th><th></th></tr></thead><tbody>${state.edited.map((m, i) => html`<tr>
    ${[["title", "Qwen 7B"], ["name", "qwen2.5-coder:7b"], ["host", "этот компьютер"]].map(([key, hint]) => html`<td><input type="text" data-model="${i}" data-key="${key}" value="${m[key]}" placeholder="${hint}" aria-label="${key}"></td>`)}
    <td>${(({ ready: html`<span class="pill ok">готова</span>`, checking: html`<span class="pill">проверяю</span>`, offline: html`<span class="pill failed">нет связи</span>`, absent: html`<span class="pill anomaly">не скачана</span>` })[state.models.find((x) => x.key === m.key)?.status] ?? html`<span class="soft">сохраните</span>`)}</td>
    <td><button class="icon-btn" data-act="model-drop" data-index="${i}" ${state.edited.length > 1 ? "" : html`disabled`} title="Убрать" aria-label="Убрать">${icon.close}</button></td></tr>`)}</tbody></table></div>
  <div class="row"><button class="btn primary" data-act="models-save">Сохранить</button><button class="btn" data-act="model-add">${icon.plus}Добавить модель</button></div></section>`;

const detailCharts = (models) => html`
  <section class="card stack"><h2>На что уходит время</h2>${stacked(models.map((m) => ({ name: m.name, values: m.shares, note: `${number(m.total.p50, 1)} с` })), SHARES, (v) => percent(v))}${legend(SHARES)}<p class="soft small">Справа медиана времени на одну починку.</p></section>
  <section class="card stack"><h2>Скорость</h2><h3>До первого токена</h3>${strips(models.map((m) => ({ name: m.name, data: m.ttft })), "с")}<h3>Один запрос к модели</h3>${strips(models.map((m) => ({ name: m.name, data: m.call })), "с")}<h3>Починка целиком</h3>${strips(models.map((m) => ({ name: m.name, data: m.total })), "с")}<p class="soft small">Точка это одно измерение, черта и число справа это медиана.</p></section>
  <section class="card stack"><h2>Чем занят контекст</h2>${stacked(models.map((m) => ({ name: m.name, values: m.context, note: m.context ? percent(1 - m.context.free / m.num_ctx) : "" })), CONTEXT, (v, s) => `${number(v)} токенов (${percent(s, 1)})`)}${legend(CONTEXT)}<p class="soft small">В среднем на запрос, справа занятая доля. Части входа это оценка по длине текста.</p></section>`;

const VERDICTS = { верно: ["Верно", "ok"], ложно: ["Ложная починка", "failed"], отказ: ["Модель отказалась", ""], лимит: ["Кончились попытки", "anomaly"], сбой: ["Сбой агента", "failed"] };

function statsPage({ id }) {
  const tabs = html`<h1>Статистика</h1><nav class="tabs"><a href="#/stats" ${id ? "" : html`aria-current="page"`}>В приложении</a><a href="#/stats/experiments" ${id ? html`aria-current="page"` : ""}>Эксперименты</a></nav>`;
  if (!id) {
    const s = state.stats;
    if (!s) return html`${tabs}<p class="soft">Считаю…</p>`;
    if (!s.models.length) return html`${tabs}<section class="card empty"><h2>Починок ещё не было</h2><p>Здесь появятся время, токены и решения по каждой модели.</p></section>`;
    return html`${tabs}<section class="card facts"><div class="fact"><b>${number(s.runs.total)}</b><span class="soft">запусков</span></div><div class="fact"><b>${number(s.runs.failed)}</b><span class="soft">упало</span></div><div class="fact"><b>${number(s.runs.anomaly)}</b><span class="soft">с отклонением в данных</span></div><div class="fact"><b>${number(s.models.reduce((a, m) => a + m.repairs, 0))}</b><span class="soft">починок агентом</span></div></section>
      <section class="card stack"><h2>Чем кончились починки</h2><div class="scroll"><table class="data"><thead><tr><th>Модель</th><th class="r">Починок</th><th>Итоги</th></tr></thead><tbody>${s.models.map((m) => html`<tr><td>${m.name}</td><td class="r">${m.repairs}</td><td><span class="row" style="gap:6px">${Object.entries(m.outcomes).map(([k, n]) => html`<span class="pill ${OUTCOMES[k][1]}">${OUTCOMES[k][0]}: ${n}</span>`)}</span></td></tr>`)}</tbody></table></div><p class="soft small">Правильного ответа в настоящей работе нет, поэтому здесь решения человека, а не доля верных починок. Она есть в экспериментах.</p></section>
      ${detailCharts(s.models)}<section class="card stack"><h2>Все показатели</h2>${numbersTable(s.models)}</section><section class="card stack"><h2>Состав контекста</h2>${contextTable(s.models)}</section>`;
  }
  const e = state.experiment;
  const pick = html`<label class="field" style="max-width:520px"><span>Эксперимент</span><select data-act="experiment">${state.experiments.map((x) => html`<option value="${x.name}/${x.set}" ${e?.name === x.name && e?.set === x.set ? html`selected` : ""}>${x.name}, ${x.set === "test" ? "тестовые поломки" : "отладочные поломки"}</option>`)}</select></label>`;
  if (!e) return html`${tabs}${state.experiments.length ? pick : ""}<p class="soft">${state.experiments.length ? "Считаю…" : "Эксперименты видны, только если запустить приложение из репозитория проекта."}</p>`;
  return html`${tabs}${pick}
    <section class="card stack"><h2>Верно починено из исправимых</h2>${intervals(e.models.map((m) => ({ name: m.name, data: m.fix })))}<h2>Ложные среди принятых починок</h2>${intervals(e.models.map((m) => ({ name: m.name, data: m.far })))}<p class="soft small">Тонкая черта это 95% интервал. Верность проверена по эталонным хешам. ${e.test}</p></section>
    <section class="card stack"><h2>Итог по каждой поломке</h2><div class="scroll"><table class="data"><thead><tr><th>Поломка</th><th>Класс</th>${e.models.map((m) => html`<th>${m.name}</th>`)}</tr></thead><tbody>${e.incidents.map((i) => html`<tr><td>${i.title} <span class="soft small mono">${i.id}</span></td><td class="mono small">${i.class}</td>${i.verdicts.map((v) => html`<td>${v ? html`<span class="pill ${VERDICTS[v][1]}">${VERDICTS[v][0]}</span>` : ""}</td>`)}</tr>`)}</tbody></table></div></section>
    ${detailCharts(e.models)}
    ${e.tables.map((t) => html`<section class="card stack"><h2>${t.title}</h2><div class="scroll"><table class="data"><thead><tr>${t.head.map((h, i) => html`<th class="${i ? "r" : ""}">${h}</th>`)}</tr></thead><tbody>${t.rows.map((r) => html`<tr>${r.map((c, i) => html`<td class="${i ? "r" : ""}">${c}</td>`)}</tr>`)}</tbody></table></div></section>`)}
    <section class="card stack"><h2>Время этапов проверки и железо</h2>${numbersTable(e.models)}</section>`;
}

function draw() {
  const r = route();
  drawSide();
  const view = { p: () => pipelinePage(r), new: newPage, models: modelsPage, stats: () => statsPage(r) }[r.kind] ?? (state.pipelines.length ? () => html`` : welcome);
  put(page, html`<div class="wrap">${view()}</div>`);
  tick();
}

// Данные с сервера

async function refresh() {
  const r = route();
  [state.pipelines, state.models] = await Promise.all([get("pipelines"), get("models")]);
  if (r.kind === "p") {
    const p = await get(`pipelines/${r.id}`);
    const rid = r.tab === "run" ? r.run : p.runs[0]?.id;
    const run = rid && ["tasks", "run"].includes(r.tab) ? await get(`pipelines/${r.id}/runs/${rid}`) : null;
    if (location.hash && route().id !== r.id) return;
    state.pipeline = p;
    state.run = run;
  }
  if (r.kind === "stats" && !r.id) state.stats = await get("stats");
}

async function open() {
  const r = route();
  if (!r.kind && state.pipelines.length) return location.replace(`#/p/${state.pipelines[0].id}`);
  state.pipeline = state.pipeline?.id === r.id ? state.pipeline : null;
  Object.assign(state, { run: null, draft: null, found: null, database: null, stats: null, edited: [] });
  try {
    await refresh();
    if (!r.kind && state.pipelines.length) return location.replace(`#/p/${state.pipelines[0].id}`);
    if (r.kind === "models") state.edited = state.models.map(({ key, title, name, host }) => ({ key, title, name, host }));
    if (r.kind === "p" && ["database", "settings"].includes(r.tab)) state.database = await get(`pipelines/${r.id}/database`);
    if (r.kind === "p" && r.tab === "settings") {
      state.found = await inspect(state.pipeline.settings.folder);
      state.draft = structuredClone(state.pipeline.settings);
      state.clean = JSON.stringify(state.draft);
    }
    if (r.kind === "stats" && r.id) {
      state.experiments = await get("experiments");
      draw();
      if (state.experiments.length && !state.experiment) state.experiment = await get(`experiments/${state.experiments[0].name}/${state.experiments[0].set}`);
    }
  } catch (error) { toast(error.message); }
  draw();
}

let timer, lost = false;
async function loop() {
  clearTimeout(timer);
  const r = route();
  // Форму не обновляем: человек в этот момент её заполняет.
  if (!document.hidden && !["new", "models"].includes(r.kind) && !(r.kind === "stats" && r.id) && r.tab !== "settings") {
    try { await refresh(); if (location.hash === "" || route().id === r.id) draw(); lost = false; }
    catch (error) { if (!lost) toast(error.message); lost = true; }
  }
  timer = setTimeout(loop, state.pipelines.some((p) => p.busy) ? 800 : 4000);
}
const tick = () => document.querySelectorAll("[data-since]").forEach((e) => { e.textContent = `${Math.max(0, Math.round(Date.now() / 1000 - e.dataset.since))} с`; });
setInterval(tick, 1000);

// Действия

const act = async (path, body, method = "POST") => { const result = await api(method, path, body ?? {}); await loop(); return result; };
const pid = () => route().id, rid = () => state.run.id;
const show = (title, body) => {
  dialog.innerHTML = String(html`<div class="dialog-head"><h2>${title}</h2><button class="icon-btn" data-act="close" aria-label="Закрыть">${icon.close}</button></div><div class="dialog-body">${body}</div>`);
  dialog.showModal();
};
/** Вопрос перед действием, которое не отменить. */
const sure = (title, text, button) => new Promise((resolve) => {
  show(title, html`<div class="stack"><p>${text}</p><div class="row"><button class="btn danger" data-answer="1">${button}</button><button class="btn" data-answer="">Отмена</button></div></div>`);
  dialog.onclick = (e) => { const b = e.target.closest("[data-answer]"); if (b) { dialog.returnValue = b.dataset.answer; dialog.close(b.dataset.answer); } };
  dialog.onclose = () => { resolve(dialog.returnValue === "1"); dialog.returnValue = ""; dialog.onclose = dialog.onclick = null; };
});

const actions = {
  async run(d) { await act(`pipelines/${pid()}/run`, d.file ? { files: [d.file] } : {}); if (route().tab !== "tasks") location.hash = `#/p/${pid()}`; },
  repair: () => act(`pipelines/${pid()}/runs/${rid()}/repair`, { model: state.pipeline.settings.agent.model }),
  cancel: () => act(`pipelines/${pid()}/runs/${rid()}/cancel`),
  async apply() { await act(`pipelines/${pid()}/runs/${rid()}/apply`); location.hash = `#/p/${pid()}`; },
  reject: () => act(`pipelines/${pid()}/runs/${rid()}/reject`),
  async rollback() { await act(`pipelines/${pid()}/runs/${rid()}/rollback`); toast("Старая версия возвращена"); },
  async accept() {
    if (!(await sure("Обновить норму?", "Текущая статистика базы заменит прежнюю норму. Следующие запуски будут сверяться с ней.", "Обновить норму"))) return;
    await act(`pipelines/${pid()}/norm`);
    if (route().tab === "database") { state.database = await get(`pipelines/${pid()}/database`); draw(); }
    toast("Норма обновлена");
  },
  async code(d) { const { text } = await get(`pipelines/${pid()}/file?name=${encodeURIComponent(d.file)}`); show(d.file, html`<pre class="log" style="max-height:none">${text}</pre>`); },
  async dialog() { const { text } = await get(`pipelines/${pid()}/runs/${rid()}/dialog`); show("Переписка с моделью", html`<pre class="log" style="max-height:none">${text}</pre>`); },
  close: () => dialog.close(),
  open: (d) => { location.hash = `#/p/${pid()}/run/${d.run}`; },
  async examples() { await api("POST", "examples", {}); await open(); },
  theme() {
    const dark = document.documentElement.dataset.theme ? document.documentElement.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
    document.documentElement.dataset.theme = dark ? "light" : "dark";
    localStorage.setItem("theme", document.documentElement.dataset.theme);
  },
  // Настройки
  async "pick-folder"() { const { path } = await api("POST", "pick", { kind: "folder" }); if (path) { state.folder = path; draw(); await actions.inspect(); } },
  async inspect() {
    state.folder = document.getElementById("folder").value;
    state.found = await inspect(state.folder);
    state.draft = blank(state.found, state.models.findLast((m) => m.status === "ready")?.key ?? state.models[0].key);
    draw();
  },
  async "pick-db"() {
    const { path } = await api("POST", "pick", { kind: "file" });
    if (!path) return;
    const root = `${state.draft.folder.replaceAll("\\", "/").replace(/\/$/, "")}/`;
    state.draft.db = path.toLowerCase().startsWith(root.toLowerCase()) ? path.slice(root.length) : path;
    draw();
  },
  editable: (d, input) => { state.draft.editable = input.checked ? [...state.draft.editable, d.file] : state.draft.editable.filter((f) => f !== d.file); draw(); },
  day: (d, input) => { const s = state.draft.schedule, n = Number(d.day); s.days = input.checked ? [...s.days, n].sort() : s.days.filter((x) => x !== n); draw(); },
  move: (d) => { const t = state.draft.tasks, i = t.findIndex((x) => x.file === d.file); t.splice(i + Number(d.by), 0, ...t.splice(i, 1)); draw(); },
  drop: (d) => { state.draft.tasks = state.draft.tasks.filter((t) => t.file !== d.file); draw(); },
  include: (d) => { state.draft.tasks.push({ file: d.file, title: state.found.scripts.find((s) => s.file === d.file).title, args: "" }); draw(); },
  discard: () => { if (route().kind === "new") { state.draft = state.found = null; draw(); } else open(); },
  async save() {
    if (route().kind === "new") {
      const { id } = await api("POST", "pipelines", state.draft);
      location.hash = `#/p/${id}`;
      return;
    }
    await api("PUT", `pipelines/${pid()}/settings`, state.draft);
    await open();
    toast("Настройки сохранены");
  },
  async forget() {
    if (!(await sure("Убрать пайплайн из приложения?", "Удалятся его настройки, норма и история запусков. Папка со скриптами и база останутся как есть.", "Убрать"))) return;
    await api("DELETE", `pipelines/${pid()}`);
    state.pipelines = [];
    location.hash = "#/";
  },
  // Модели
  "model-add": () => { state.edited.push({ key: `m${Date.now()}`, title: "", name: "", host: "" }); draw(); },
  "model-drop": (d) => { state.edited.splice(d.index, 1); draw(); },
  async "models-save"() { state.models = await api("PUT", "models", { models: state.edited }); draw(); toast("Модели сохранены"); },
};

const changes = {
  async model(input) { await act(`pipelines/${pid()}/model`, { model: input.value }, "PUT"); },
  async experiment(input) { state.experiment = null; draw(); state.experiment = await get(`experiments/${input.value}`); draw(); },
};

const guard = (work) => Promise.resolve().then(work).catch((error) => toast(error.message));
document.addEventListener("click", (e) => {
  const target = e.target.closest("[data-act]");
  if (!target || target.disabled || target.tagName === "SELECT") return;
  // Галочка внутри label приходит вторым событием, само нажатие на label пропускаем.
  if (target.tagName === "TR" && e.target.closest("a")) return;
  guard(async () => {
    if (target.tagName === "BUTTON") target.disabled = true;
    try { await actions[target.dataset.act](target.dataset, target); } finally { if (target.tagName === "BUTTON") target.disabled = false; }
  });
});
document.addEventListener("input", (e) => {
  if (e.target.dataset.model !== undefined) state.edited[e.target.dataset.model][e.target.dataset.key] = e.target.value.trim();
});
document.addEventListener("change", (e) => {
  const input = e.target;
  if (input.tagName === "SELECT" && changes[input.dataset.act]) return guard(() => changes[input.dataset.act](input));
  if (input.dataset.bind && state.draft) { setField(state.draft, input); draw(); }
});
document.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.id === "folder") guard(actions.inspect); });
addEventListener("hashchange", () => { scrollTo(0, 0); open(); });
document.addEventListener("visibilitychange", () => { if (!document.hidden) loop(); });

await open();
loop();
