// Настройки пайплайна. Одна форма и для нового, и для готового.
import { get, html, icon, number } from "./util.js";

export const blank = (found, model) => ({
  name: found.name, folder: found.folder, mode: found.scripts.length > 1 ? "separate" : "chain",
  tasks: found.scripts.map(({ file, title }) => ({ file, title, args: "" })), editable: found.scripts.map((s) => s.file),
  db: found.databases[0] ?? "", tests: found.tests[0] ?? "", python: found.python ?? "", timeout: 120, restore_db: true,
  stats: { enabled: true, rows_pct: 10, sum_pct: 10, null_pp: 1, tables: {} }, agent: { model, start: "manual", apply: "manual" },
  schedule: { kind: "off", minutes: 60, time: "06:00", days: [0, 1, 2, 3, 4, 5, 6] },
});

/** Правило таблицы или колонки. Создаём при первом изменении, чтобы хранить только отличия. */
const rule = (draft, table, column) => {
  const own = (draft.stats.tables[table] ??= { check: true, rows_pct: null, columns: {} });
  return column === undefined ? own : (own.columns[column] ??= { check: true, sum_pct: null, null_pp: null });
};

export function setField(draft, input) {
  const { bind, table, column, task } = input.dataset;
  const value = input.type === "checkbox" ? input.checked : input.type === "number" ? (input.value === "" ? null : Number(input.value)) : input.value;
  if (table !== undefined) rule(draft, table, column)[bind] = value;
  else if (task !== undefined) draft.tasks.find((t) => t.file === task)[bind] = value;
  else {
    const path = bind.split(".");
    const last = path.pop();
    path.reduce((o, k) => o[k], draft)[last] = value;
  }
}

const on = (yes) => (yes ? html`checked` : "");
const text = (bind, value, hint = "") => html`<input type="text" id="f-${bind}" data-bind="${bind}" value="${value}" placeholder="${hint}" spellcheck="false" autocomplete="off">`;
const choice = (bind, value, current, title, about, disabled = false) => html`<label class="choice"><input type="radio" name="${bind}" data-bind="${bind}" value="${value}" ${on(value === current)} ${disabled ? html`disabled` : ""}><span><b>${title}</b><br><span class="soft small">${about}</span></span></label>`;
const limit = (bind, value, unit, title) => html`<label class="field"><span>${title}</span><span class="with-unit"><input type="number" min="0" step="any" id="f-${bind}" data-bind="${bind}" value="${value}"><span class="soft">${unit}</span></span></label>`;

function scripts(draft, found) {
  const chosen = draft.tasks.map((t) => t.file);
  const rest = found.scripts.filter((s) => !chosen.includes(s.file));
  const other = [...new Set([...found.scripts.map((s) => s.file), ...found.sql])].filter((f) => !chosen.includes(f));
  return html`<div class="scroll"><table class="data"><thead><tr><th>Скрипт</th><th>Название</th><th>Аргументы</th><th>Агент может менять</th><th></th></tr></thead><tbody>
    ${draft.tasks.map((t, i) => html`<tr><td class="mono">${t.file}</td>
      <td><input type="text" data-bind="title" data-task="${t.file}" value="${t.title}" placeholder="как в приложении" aria-label="Название ${t.file}"></td>
      <td><input type="text" data-bind="args" data-task="${t.file}" value="${t.args}" placeholder="нет" aria-label="Аргументы ${t.file}"></td>
      <td><input type="checkbox" data-act="editable" data-file="${t.file}" ${on(draft.editable.includes(t.file))} aria-label="Агент может менять ${t.file}"></td>
      <td><span class="row" style="gap:0;flex-wrap:nowrap;justify-content:flex-end"><button class="icon-btn" data-act="move" data-file="${t.file}" data-by="-1" ${i ? "" : html`disabled`} title="Выше" aria-label="Выше">${icon.up}</button>
        <button class="icon-btn" data-act="move" data-file="${t.file}" data-by="1" ${i < draft.tasks.length - 1 ? "" : html`disabled`} title="Ниже" aria-label="Ниже">${icon.down}</button>
        <button class="icon-btn" data-act="drop" data-file="${t.file}" ${draft.tasks.length > 1 ? "" : html`disabled`} title="Не запускать" aria-label="Не запускать">${icon.close}</button></span></td></tr>`)}
    </tbody></table></div>
    ${rest.length ? html`<div class="stack" style="gap:8px"><span class="label">Не запускаются</span><div class="row">${rest.map((s) => html`<button class="btn" data-act="include" data-file="${s.file}">${icon.plus}<span class="mono">${s.file}</span></button>`)}</div></div>` : ""}
    ${other.length ? html`<div class="stack" style="gap:8px"><span class="label">Другие файлы, которые агенту можно менять</span><div class="row" style="gap:8px 20px">${other.map((f) => html`<label class="check"><input type="checkbox" data-act="editable" data-file="${f}" ${on(draft.editable.includes(f))}><span class="mono">${f}</span></label>`)}</div></div>` : ""}`;
}

function tables(draft, stats) {
  const names = Object.keys(stats ?? {});
  if (!names.length) return html`<p class="soft">Таблицы появятся здесь, когда в базе будут данные. До этого действуют общие допуски.</p>`;
  const s = draft.stats;
  return html`<div class="stack"><p class="soft">Пустое поле значит общий допуск. Таблицы, куда источник загружается без изменений, лучше не сверять: после починки кода источник останется прежним.</p>
    ${names.map((name) => {
      const own = s.tables[name] ?? { check: true, rows_pct: null, columns: {} }, now = stats[name];
      const field = (bind, value, common, column, label) => html`<input type="number" min="0" step="any" data-bind="${bind}" data-table="${name}" ${column === undefined ? "" : html`data-column="${column}"`} value="${value}" placeholder="${number(common, 2)}" aria-label="${label}">`;
      return html`<details data-key="limits-${name}"><summary><span class="mono">${name}</span><span class="soft small">${own.check ? "сверяется" : "не сверяется"}</span></summary><div class="stack">
        <div class="row" style="gap:12px 28px"><label class="check"><input type="checkbox" data-bind="check" data-table="${name}" data-redraw ${on(own.check)}>Сверять таблицу</label>
        <label class="check">Число строк, ±% ${html`<span style="width:92px">${field("rows_pct", own.rows_pct, s.rows_pct, undefined, `Допуск строк ${name}`)}</span>`}</label></div>
        <div class="scroll"><table class="data"><thead><tr><th>Колонка</th><th>Тип</th><th>Сверять</th><th class="r">Сумма, ±%</th><th class="r">Пустые, п.п.</th></tr></thead><tbody>
        ${Object.entries(now.columns).map(([column, type]) => {
          const c = own.columns[column] ?? { check: true, sum_pct: null, null_pp: null };
          return html`<tr class="${c.check && own.check ? "" : "off"}"><td class="mono">${column}</td><td class="soft small">${type}</td><td><input type="checkbox" data-bind="check" data-table="${name}" data-column="${column}" data-redraw ${on(c.check)} aria-label="Сверять ${column}"></td>
            <td class="r">${column in now.sum ? field("sum_pct", c.sum_pct, s.sum_pct, column, `Допуск суммы ${column}`) : html`<span class="soft">не число</span>`}</td><td class="r">${field("null_pp", c.null_pp, s.null_pp, column, `Допуск пустых ${column}`)}</td></tr>`;
        })}</tbody></table></div></div></details>`;
    })}</div>`;
}

const DAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"];

function schedule(draft) {
  const s = draft.schedule;
  return html`<section class="card stack"><h2>Запуск по расписанию</h2>
    <div class="choices">${choice("schedule.kind", "off", s.kind, "Выключен", "Только кнопкой")}${choice("schedule.kind", "interval", s.kind, "Через равное время", "Например, каждый час")}${choice("schedule.kind", "daily", s.kind, "В заданное время", "Каждый день или по дням недели")}</div>
    ${s.kind === "interval" ? html`<label class="field"><span>Запускать каждые</span><span class="with-unit"><input type="number" min="1" max="10080" id="f-minutes" data-bind="schedule.minutes" value="${s.minutes}"><span class="soft">мин</span></span></label>` : ""}
    ${s.kind === "daily" ? html`<div class="row" style="gap:16px 28px;align-items:flex-end"><label class="field"><span>Время</span><input type="time" id="f-time" data-bind="schedule.time" value="${s.time}" style="width:130px"></label>
      <div class="stack" style="gap:8px"><span class="label">Дни недели</span><div class="row" style="gap:8px 16px">${DAYS.map((name, n) => html`<label class="check"><input type="checkbox" id="day-${n}" data-act="day" data-day="${n}" ${on(s.days.includes(n))}>${name}</label>`)}</div></div></div>` : ""}
    ${s.kind === "off" ? "" : html`<p class="soft small">Работает, пока приложение открыто и компьютер не спит. Пропущенный запуск не догоняется. Если правка агента ждёт вашего решения, запуски приостановлены.</p>`}</section>`;
}

export function form(draft, found, stats, models, isNew, dirty) {
  const checked = draft.tests || (draft.db && draft.stats.enabled);
  return html`<div class="stack" style="gap:20px" id="form">
    <section class="card stack"><h2>Папка и скрипты</h2>
      <div class="fields"><label class="field"><span>Название</span>${text("name", draft.name)}</label><div class="field"><span>Папка</span><span class="mono" style="overflow-wrap:anywhere;padding-top:8px">${draft.folder}</span></div></div>
      <div class="choices">${choice("mode", "separate", draft.mode, "Отдельные скрипты", "У каждого своя задача, можно запускать по одному")}${choice("mode", "chain", draft.mode, "Шаги по порядку", "Если шаг упал, следующие не запускаются")}</div>
      ${scripts(draft, found)}
      <label class="field"><span>Python для скриптов</span>${text("python", draft.python, "Python самого приложения")}<span class="soft small">${draft.python ? "Полный путь к Python, в котором стоят библиотеки проекта" : "Окружение .venv не найдено. Если скриптам нужны свои библиотеки, укажите полный путь к python.exe проекта"}</span></label></section>
    <section class="card stack"><h2>База и проверка данных</h2>
      <label class="field"><span>Путь к базе DuckDB</span><span class="row" style="flex-wrap:nowrap">${text("db", draft.db, "например shop.duckdb, можно оставить пустым")}<button class="btn" data-act="pick-db">Выбрать</button></span>
        <span class="soft small">Агент проверяет правку на копии этой базы. Если пути нет, проверка увидит только, что скрипт не упал.</span></label>
      ${draft.db ? html`<label class="check"><input type="checkbox" data-bind="stats.enabled" data-redraw ${on(draft.stats.enabled)}>Сверять статистику таблиц с нормой</label>
      ${draft.stats.enabled ? html`<div class="stack" style="gap:8px"><span class="label">Общие допуски</span><div class="fields">${limit("stats.rows_pct", draft.stats.rows_pct, "%", "Число строк, ±")}${limit("stats.sum_pct", draft.stats.sum_pct, "%", "Сумма колонки, ±")}${limit("stats.null_pp", draft.stats.null_pp, "п.п.", "Доля пустых и NaN, ±")}</div></div>
        <h3>Свои допуски для таблиц и колонок</h3>${tables(draft, stats)}` : ""}
      <label class="check"><input type="checkbox" data-bind="restore_db" ${on(draft.restore_db)}>Возвращать базу, если запуск упал</label>` : ""}</section>
    ${schedule(draft)}
    <section class="card stack"><h2>Агент</h2>
      <label class="field" style="max-width:340px"><span>Модель</span><select data-bind="agent.model">${models.map((m) => html`<option value="${m.key}" ${m.key === draft.agent.model ? html`selected` : ""}>${m.title}</option>`)}</select></label>
      <div class="stack" style="gap:8px"><span class="label">Если скрипт упал или данные отклонились</span><div class="choices">${choice("agent.start", "manual", draft.agent.start, "Ждать кнопки", "Агент начнёт, когда вы нажмёте «Починить»")}${choice("agent.start", "auto", draft.agent.start, "Чинить сразу", "Агент начнёт сам")}</div></div>
      <div class="stack" style="gap:8px"><span class="label">Когда правка прошла проверку</span><div class="choices">${choice("agent.apply", "manual", draft.agent.apply, "Показать мне", "Правка применится после подтверждения")}${choice("agent.apply", "auto", draft.agent.apply, "Применить сразу", checked ? "Если запуск после правки не пройдёт, код и база вернутся" : "Сначала укажите базу со сверкой или тесты", !checked)}</div></div></section>
    <section class="card"><details data-key="more"><summary>Дополнительно</summary><div class="fields">
      <label class="field"><span>Тесты pytest</span>${text("tests", draft.tests, "нет")}<span class="soft small">Папка или файл внутри папки пайплайна</span></label>
      <label class="field"><span>Предел времени на скрипт</span><span class="with-unit"><input type="number" min="1" max="7200" data-bind="timeout" value="${draft.timeout}"><span class="soft">с</span></span></label></div></details></section>
    ${isNew || dirty ? html`<div class="save"><button class="btn primary" data-act="save">${isNew ? "Добавить пайплайн" : "Сохранить"}</button><button class="btn quiet" data-act="discard">Отменить</button></div>` : ""}
    ${isNew ? "" : html`<div><button class="btn quiet danger" data-act="forget">Убрать из приложения</button></div>`}</div>`;
}

export const inspect = (folder) => get(`inspect?folder=${encodeURIComponent(folder)}`);
