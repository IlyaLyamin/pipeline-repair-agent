// Подробности одного запуска: что случилось, работа агента, правка, статистика.
import { CONTEXT, OUTCOMES, SHARES, STAGES, contextTable, legend, numbersTable, stacked } from "./charts.js";
import { dot, fold, html, icon, moment, number, percent, plural, seconds } from "./util.js";

const CLASSES = {
  schema_drift: "изменилась структура источника", type_format: "другой формат или тип", nulls: "пустые значения", join_fanout: "дубли",
  filter_time: "фильтр или дата", silent_logic: "ошибка в расчёте", unrecoverable: "данные потеряны",
};
export const METRICS = { row_count: "строк", sum: "сумма", null_share: "доля пустых" };
export const STATUS = { ok: "Прошёл", failed: "Упал", anomaly: "Отклонение", running: "Идёт", stopped: "Прерван" };
const TRIGGERS = { manual: "вручную", schedule: "по расписанию", fix: "после правки", auto_fix: "после правки, автоматически" };

const value = (row, key) => (row.missing && key === "current" ? "нет в базе" : row.metric === "null_share" ? percent(row[key], 2) : number(row[key], row.metric === "sum" ? 2 : 0));
export const change = (metric, norm, now) => {
  const sign = (v) => (v > 0 ? "+" : v < 0 ? "−" : "");
  if (metric === "null_share") return `${sign(now - norm)}${number(Math.abs(now - norm) * 100, 2)} п.п.`;
  if (!norm) return now ? "было 0" : "0%";
  const share = (now - norm) / Math.abs(norm);
  return `${sign(share)}${number(Math.abs(share) * 100, 1)}%`;
};
const allowed = (row) => (row.metric === "null_share" ? `до ${number(row.limit.absolute * 100, 2)} п.п.` : `±${number(row.limit.relative * 100, 1)}%`);

export function checksTable(rows, key) {
  const strange = rows.filter((r) => !r.ok);
  const table = (list) => html`<div class="scroll"><table class="data"><thead><tr><th>Что сверяли</th><th class="r">Норма</th><th class="r">Сейчас</th><th class="r">Изменение</th><th class="r">Допуск</th><th></th></tr></thead>
    <tbody>${list.map((r) => html`<tr><td><span class="mono">${r.table}${r.column ? `.${r.column}` : ""}</span> <span class="soft">${METRICS[r.metric]}</span></td>
      <td class="r">${value(r, "baseline")}</td><td class="r">${value(r, "current")}</td><td class="r ${r.ok ? "" : "warn"}">${r.missing ? "пропала" : change(r.metric, r.baseline, r.current)}</td>
      <td class="r soft">${allowed(r)}</td><td class="r">${r.ok ? html`<span class="good">в норме</span>` : html`<span class="warn">отклонение</span>`}</td></tr>`)}</tbody></table></div>`;
  return html`<div class="stack">${strange.length ? table(strange) : html`<p>${plural(rows.length, "число сверено", "числа сверены", "чисел сверено")} с нормой, все в допуске.</p>`}
    ${fold(`${key}-all`, `Все сверенные числа: ${rows.length}`, table(rows))}</div>`;
}

const label = (settings, file) => settings.tasks.find((t) => t.file === file)?.title || file;

function headline(run, settings) {
  const failed = run.tasks.find((t) => t.status === "failed");
  if (run.status === "running") {
    const active = run.tasks.find((t) => t.status === "running");
    return [{ tests: "Идут тесты", checks: "Сверяю статистику с нормой" }[run.stage] ?? `Работает «${label(settings, active?.file ?? run.tasks[0].file)}»`, ""];
  }
  if (run.status === "stopped") return ["Запуск прерван", run.error];
  if (run.status === "ok") return [run.accepted ? "Данные приняты как норма" : "Всё прошло", ""];
  if (run.status === "anomaly") {
    const strange = run.checks.filter((r) => !r.ok);
    if (!strange.length) return ["Не получилось прочитать базу", run.report.error_excerpt];
    const first = strange.find((r) => r.metric === "row_count") ?? strange[0];
    const text = first.missing ? `${first.table}${first.column ? `.${first.column}` : ""} нет в базе` : `${first.table}${first.column ? `.${first.column}` : ""}: ${METRICS[first.metric]} ${change(first.metric, first.baseline, first.current)}`;
    return ["Ошибки нет, но данные отклонились от нормы", `${text}${strange.length > 1 ? `, и ещё ${plural(strange.length - 1, "отклонение", "отклонения", "отклонений")}` : ""}`];
  }
  const text = failed?.log || run.tests_log || run.report?.error_excerpt || "";
  const lines = text.split("\n").filter((l) => l.trim());
  const line = lines.findLast((l) => /^\w[\w.]*(Error|Exception)\b/.test(l)) ?? lines.at(-1) ?? "";
  return [failed ? `Упал «${label(settings, failed.file)}»` : "Не прошли тесты", line];
}

const callName = (call) => call.stage === "diagnose" ? "Диагноз" : `Попытка ${call.iteration}`;

// Из лога берём строку с самой ошибкой, а не подчёркивание ^^^ под кодом.
const errorLine = (log) => {
  const lines = log.split("\n").filter((l) => /[^\s^~]/.test(l));
  return lines.findLast((l) => /^[\w.]*(Error|Exception)\b/.test(l)) ?? lines.at(-1) ?? "";
};

function agentSteps(repair) {
  const steps = [];
  const last = repair.events.at(-1)?.time;
  const live = ["starting", "working"].includes(repair.status);
  const add = (status, title, text = "", time = "") => steps.push(html`<li>${dot(status)}<div><div>${title}</div>${text}</div><span class="soft small num">${time}</span></li>`);
  repair.events.forEach((e, i) => {
    const next = repair.events[i + 1];
    const spent = next ? seconds((next.time - e.time) * 1000) : live && e.time === last ? html`<span data-since="${e.time}"></span>` : "";
    if (e.kind === "loading") add(next ? "ok" : live ? "running" : "failed", next ? "Модель загружена" : "Загружаю модель", "", spent);
    if (e.kind === "ask" && !next) add(live ? "running" : "failed", e.stage === "diagnose" ? "Модель ищет причину" : `Попытка ${e.iteration}: модель пишет правку`, "", spent);
    if (e.kind === "diagnosis") {
      const asked = repair.events[i - 1];
      add(e.can_fix ? "ok" : "anomaly", html`Диагноз: ${e.reason}`, e.category ? html`<div class="soft small">${CLASSES[e.category] ?? e.category}</div>` : "", asked ? seconds((e.time - asked.time) * 1000) : "");
    }
    if (e.kind === "bad_answer") add("failed", `Попытка ${e.iteration}: ответ не по формату`);
    if (e.kind === "answer") {
      const asked = repair.events[i - 1];
      add(e.can_fix ? "ok" : "anomaly", html`Попытка ${e.iteration}: ${e.reason}`, html`<div class="soft small">${CLASSES[e.category] ?? e.category}${e.can_fix ? "" : ", кодом не исправить"}</div>`, asked ? seconds((e.time - asked.time) * 1000) : "");
      if (e.can_fix && !next) add(live ? "running" : "failed", "Проверяю правку на копии", "", spent);
    }
    if (e.kind === "repeat") add("failed", `Такая же правка, как в попытке ${e.repeat_of}, второй раз не проверяю`);
    if (e.kind === "verified") {
      const r = e.report, bad = r.failed_stage;
      const why = bad ? (r.policy_violations[0] ?? (r.anomalies.length ? `${plural(r.anomalies.length, "отклонение", "отклонения", "отклонений")} от нормы` : errorLine(r.error_excerpt))) : "";
      add(bad ? "failed" : "ok", bad ? `Правка не прошла: ${STAGES[bad].toLowerCase()}` : "Правка прошла проверку на копии",
        html`${why ? html`<div class="error-line">${why}</div>` : ""}<div class="stages">${Object.entries(e.stage_ms).map(([k, ms]) => html`<span class="${k === bad ? "bad" : ""}">${STAGES[k]} ${seconds(ms)}</span>`)}</div>`,
        seconds(Object.values(e.stage_ms).reduce((a, b) => a + b, 0)));
    }
  });
  if (!steps.length) add(live ? "running" : "waiting", live ? "Готовлю копию папки и базы" : "Агент не передаёт свои шаги, виден только итог");
  return html`<ol class="steps">${steps}</ol>`;
}

const diff = (files) => files.map((f) => html`<div class="diff"><header>${f.file}</header><div class="lines"><table><tbody>${f.lines.map((l) => l.kind === "gap"
  ? html`<tr class="gap"><td colspan="4"></td></tr>`
  : html`<tr class="${l.kind}"><td class="n">${l.left}</td><td class="n">${l.right}</td><td>${{ old: "−", new: "+" }[l.kind] ?? " "}</td><td>${l.text}</td></tr>`)}</tbody></table></div></div>`);

function agentCard(run, busy) {
  const r = run.repair;
  const live = ["starting", "working", "cancelling"].includes(r.status);
  const [title, kind] = OUTCOMES[r.status];
  const button = (act, text, look = "") => html`<button class="btn ${look}" data-act="${act}" ${busy ? html`disabled` : ""}>${text}</button>`;
  const text = {
    escalated: "Агент считает, что правкой кода данные не вернуть. Нужен человек.",
    gave_up: "Ни одна правка не прошла проверку, код остался прежним. Попробуйте модель сильнее или посмотрите сами.",
    error: r.error, rejected: "Код остался прежним.", cancelled: "Код остался прежним.",
    applied: "Правка записана в файл, старая версия сохранена.",
    rolled_back: r.rollback_note || `Старая версия кода возвращена${r.db_rolled_back ? ", база тоже" : ""}.`,
  }[r.status];
  return html`<section class="card stack"><div class="row between"><h2>Агент ${r.model.title}</h2><div class="row"><span class="pill ${kind}">${title}</span>
      ${["starting", "working"].includes(r.status) ? html`<button class="btn quiet danger" data-act="cancel">Остановить</button>` : ""}</div></div>
    ${r.status === "proposed" || r.diff ? html`${r.reason ? html`<p>${r.reason}</p>` : ""}${diff(r.diff)}` : ""}
    ${text ? html`<p class="${r.status === "error" ? "bad" : ""}">${text}</p>` : ""}
    ${r.manual_reason ? html`<p class="note">${r.manual_reason}</p>` : ""}
    ${r.status === "proposed" ? html`${r.checks.length ? checksTable(r.checks, `${run.id}-fix`) : html`<p class="note">На копии скрипт прошёл, но статистику не сверяли. ${r.note}</p>`}
      <div class="row">${button("apply", "Применить и запустить", "primary")}${button("reject", "Отклонить")}<span class="soft small">Старая версия сохранится, правку можно откатить.</span></div>` : ""}
    ${r.status === "applied" ? html`<div class="row">${r.result_run ? html`<a class="btn" href="#/p/${run.pipeline}/run/${r.result_run}">Запуск после правки</a>` : ""}${button("rollback", "Откатить правку", "danger")}</div>` : ""}
    ${fold(`${run.id}-${r.number}-steps`, "Как работал агент", agentSteps(r), !["proposed", "applied", "rejected", "rolled_back"].includes(r.status))}
    ${r.metrics && !live ? fold(`${run.id}-metrics`, "Подробная статистика модели", modelNumbers(r)) : ""}
  </section>`;
}

function modelNumbers(r) {
  const m = { name: r.model.title, ...r.metrics };
  return html`<div class="stack" style="gap:24px">
    <div class="stack"><h3>На что ушло время</h3>${stacked([{ name: seconds(m.total.p50 === null ? null : m.total.p50 * 1000), values: m.shares, note: "" }], SHARES, (v) => percent(v))}${legend(SHARES)}</div>
    <div class="stack"><h3>Чем занят контекст, токенов на запрос</h3>${stacked(r.calls.filter((c) => c.context_tokens).map((c) => ({ name: callName(c), note: number(c.prompt_tokens + c.output_tokens), values: { ...c.context_tokens, output: c.output_tokens, free: c.num_ctx - c.prompt_tokens - c.output_tokens } })), CONTEXT, (v, s) => `${number(v)} (${percent(s, 1)})`)}${legend(CONTEXT)}
      <p class="soft small">Части входа это оценка по длине текста, ответ и свободное место точные.</p></div>
    <div class="stack"><h3>По запросам</h3><div class="scroll"><table class="data"><thead><tr><th>Запрос</th><th class="r">До первого токена</th><th class="r">Весь запрос</th><th class="r">Загрузка</th><th class="r">Чтение входа</th><th class="r">Генерация</th><th class="r">Вход</th><th class="r">Выход</th><th class="r">Формат</th></tr></thead>
      <tbody>${r.calls.map((c) => html`<tr><td>${callName(c)}</td><td class="r">${seconds(c.ttft_ms)}</td><td class="r">${seconds(c.e2e_ms)}</td><td class="r">${seconds(c.load_ms)}</td><td class="r">${seconds(c.prompt_eval_ms)}</td><td class="r">${seconds(c.eval_ms)}</td><td class="r">${number(c.prompt_tokens)}</td><td class="r">${number(c.output_tokens)}</td><td class="r">${c.valid_json ? "верный" : html`<span class="bad">нет</span>`}</td></tr>`)}</tbody></table></div></div>
    <div class="stack"><h3>Все показатели</h3>${numbersTable([m])}</div>
    <div class="stack"><h3>Состав контекста</h3>${contextTable([m])}</div>
    <div><button class="btn" data-act="dialog">Открыть переписку с моделью</button></div></div>`;
}

export function runView(run, settings, models) {
  const [title, line] = headline(run, settings);
  const kind = run.status === "stopped" ? "failed" : run.status;
  const broken = ["failed", "anomaly"].includes(run.status);
  const live = run.repair && ["starting", "working", "cancelling"].includes(run.repair.status);
  const settled = run.repair && ["proposed", "applied"].includes(run.repair.status);
  const model = models.find((m) => m.key === settings.agent.model);
  const logs = run.tasks.filter((t) => t.log.trim());
  return html`<section class="card"><div class="verdict">${dot(kind)}<div>
      <h2>${title}</h2>${line ? html`<p class="error-line ${kind === "failed" ? "bad" : "warn"}">${line}</p>` : ""}
      <p class="soft small" style="margin-top:6px">${moment(run.started)}, ${TRIGGERS[run.trigger]}${run.ms !== null ? `, ${seconds(run.ms)}` : ""}${run.db_restored ? ". База возвращена к состоянию до запуска" : ""}</p>
      ${run.parent ? html`<p style="margin-top:8px"><a class="btn" href="#/p/${run.pipeline}/run/${run.parent}">Что исправил агент</a></p>` : ""}
      ${run.norm_added?.length ? html`<p class="small" style="margin-top:6px">Норма сохранена для таблиц: ${run.norm_added.join(", ")}.</p>` : ""}
      ${run.status === "ok" && run.note ? html`<p class="small soft" style="margin-top:6px">${run.note}</p>` : ""}
      ${run.repair_refused ? html`<p class="note" style="margin-top:12px">Агент не запустился: ${run.repair_refused}</p>` : ""}
      ${broken && !live && !settled ? html`<div class="actions">
        <button class="btn primary" data-act="repair" ${run.can_repair || run.busy || model?.status !== "ready" ? html`disabled` : ""}>${icon.wrench}${run.repair ? "Попробовать ещё раз" : "Починить"}</button>
        ${run.status === "anomaly" ? html`<button class="btn" data-act="accept">Данные верные, обновить норму</button>` : ""}</div>
        ${run.can_repair ? html`<p class="small soft" style="margin-top:8px">${run.can_repair}</p>` : model && model.status !== "ready" ? html`<p class="small soft" style="margin-top:8px">${model.title}: ${{ offline: "нет связи с Ollama. Выберите другую модель сверху.", absent: "модель не скачана. Выберите другую модель сверху." }[model.status] ?? "проверяю связь"}</p>` : ""}` : ""}
    </div></div></section>
    ${run.repair ? agentCard(run, run.busy) : ""}
    ${run.checks.length ? html`<section class="card stack"><h2>Сверка с нормой</h2>${checksTable(run.checks, `${run.id}-run`)}</section>` : ""}
    ${logs.length || run.tests_log ? html`<section class="card">${fold(`${run.id}-log`, "Лог запуска", html`<div class="stack">${logs.map((t) => html`<div class="stack" style="gap:6px"><span class="mono soft">${t.file}</span><pre class="log">${t.log}</pre></div>`)}${run.tests_log ? html`<div class="stack" style="gap:6px"><span class="mono soft">Тесты</span><pre class="log">${run.tests_log}</pre></div>` : ""}</div>`, run.status === "failed" && !run.repair)}</section>` : ""}`;
}
