# Агент зоны B: что сделано и как запускать

Гайд по запуску. Всё ниже проверено на `main` = `a8608cf`.

## Что сделано

Полный агент починки: разбор лога без модели, диагноз с проверкой файлов и строк,
патч по диагнозу, цикл с памятью и сменой гипотезы, эскалация.

| Файл | Роль |
|---|---|
| `pipeline_repair/agent/triage.py` | `run.log` + `report.json` → `Triage` (шаг, тип ошибки, строка, классы) |
| `pipeline_repair/agent/context.py` | пакет для модели: лог, отчёт, код шага, порядок шагов, память |
| `pipeline_repair/agent/prompts/diagnose.md`, `fix.md` | правила промптов, примеры на SQL |
| `pipeline_repair/agent/diagnostician.py` | `Diagnosis` + grounding: файл и строки существуют, `load_sources.py` отклоняется |
| `pipeline_repair/agent/fixer.py` | `Patch` с диагнозом и памятью прошлых попыток |
| `pipeline_repair/agent/orchestrator.py` | цикл: до 5 попыток, до 2 диагнозов, повторы, эскалация |
| `pipeline_repair/agent/memory.py` | память попыток и поиск повторов |
| `pipeline_repair/agent/llm.py` | Ollama + `llm_calls.jsonl` по `docs/METRICS_LOG.md` |
| `scripts/run_agent.py` | запуск руками, без `run_eval.py` |
| `scripts/agent_demo.py` | полный цикл без Ollama и без CSV |
| `tests/agent/` | 119 тестов, около 1 с, без модели и данных |

`pipeline_repair/agent/schemas.py` не менялся: блок `Anomaly`/`VerifierReport` дословно.
Базовая линия A0 — `pipeline_repair/agent/simple.py` в `main`.

## Подключение к прогону

```bash
python experiments/run_eval.py --agent pipeline_repair.agent.orchestrator --model qwen2.5-coder:3b --run-id trial_3b
python experiments/run_eval.py --agent pipeline_repair.agent.simple      --model qwen2.5-coder:3b --run-id base_3b
```

В модуле есть `solve(incident, run_dir, model)` и `NUM_CTX` (`8192`, меняется
`OLLAMA_NUM_CTX`). `run_eval.py` прогревает модель сам. Кэш ответов выключен
по умолчанию, поэтому замеры честные: `from_cache=false`, времена заполнены.

## Агент в приложении

`python -m pipeline_repair` запускает этого агента по умолчанию. Для пайплайна из приложения в папке
инцидента есть `project.json`: из него берутся файлы и порядок шагов, а в промптах вместо
путей учебного пайплайна стоят файлы пользователя (`for_project` в `pipeline_repair/agent/context.py`).
События для экрана описаны в `docs/APP.md`.

## Как проверить за минуту, без данных и без модели

```bash
python -m pytest tests/agent -q      # 119 passed
python -m ruff check pipeline_repair/agent/          # All checks passed
python scripts/agent_demo.py                 # outcome fixed, iterations 2
```

`scripts/agent_demo.py` строит синтетическую поломку в `runs/demo`, отвечает заготовленными
JSON вместо модели и проверяет патч по-настоящему: правила путей, применение правок,
наличие новой колонки. Первый патч в демо специально неправильный, поэтому видно,
как работает память: `failed_stages` = `["apply", null]`.

## Как запускать на настоящих поломках

```bash
python -m pytest                                   # 14 тестов пайплайна, нужны CSV в data/raw
python chaos/generate.py                           # собрать 8 dev-поломок
python scripts/run_agent.py --incidents inc_01 --run-id manual_3b --model qwen2.5-coder:3b
python experiments/run_eval.py --agent pipeline_repair.agent.orchestrator --model qwen2.5-coder:3b --run-id trial_3b
python experiments/metrics.py trial_3b --out runs/report_3b
```

Без CSV в `data/raw` шаги с `chaos/generate.py` не работают: папка в `.gitignore`,
данные Olist в репозиторий не попадают.

## Метрики

`llm_calls.jsonl` — 20 полей, `incidents.jsonl` — 12, ровно по `docs/METRICS_LOG.md`.
Что стоит знать при разборе:

- `context_tokens` — оценка по длине частей промпта, Ollama отдаёт только сумму.
  Ключа `output` в логе агента нет, он только в `experiments/metrics.py`.
- повтор патча не проверяется: `verify()` не зовётся, попытка тратится, `repeats` растёт.
  Поэтому `len(stage_ms) == len(failed_stages)` — это проверка, что повторы не попали в лог.
- `verify_ms` замеряет агент вокруг `verify()`, `stage_ms` пишет верификатор.
- `patch` заполняется всегда, когда он был: по нему считаются скрытые хеши.
- рассуждения отключаются так же, как у A0: `think=False` моделям с возможностью
  `thinking` (проверка `can_think` в `pipeline_repair/agent/llm.py`), иначе `None`. Условие
  одинаковое для обоих агентов, иначе их нельзя сравнивать.

## Что агент намеренно не видит

`baseline/stats.json`, `oracle/`, `chaos/catalog.yaml`, строки CSV. Код шагов читается
только из `chaos/incidents/<id>/broken/`, менять разрешено только `pipeline/*.py`,
`load_sources.py` закрыт и в промпте, и в `pipeline_repair/sandbox/policy.py`.

## Известные ограничения

1. `inc_01` (колонку переименовали) и `inc_26` (колонку удалили) для агента
   пока выглядят одинаково, и новое имя колонки модель угадывает по тексту ошибки.
   A0 в `main` уже использует `find_schema_changes()`; нашему агенту нужен
   согласованный способ получить этот список, не читая `baseline/stats.json`
   самостоятельно: например, поле `schema_changes` в `report.json`.
2. Самая дорогая часть входа — код шагов: файлы короткие и даются целиком.
   При `num_ctx=8192` это спокойно влезает, на 14b стоит смотреть на `done_reason`:
   `length` значит, что ответ обрезан по `num_predict`.
3. Промпты настраивались только по восьми dev-поломкам. 22 тестовые не трогал.

## Что читать в результатах

`runs/<run_id>/incidents.jsonl` → `outcome` и `failed_stages` по каждой поломке;
`runs/<run_id>/llm_calls.jsonl` → время и токены по каждому вызову;
`runs/<run_id>/dialogs/<incident>.md` → ровно то, что видела модель на каждом шаге.
Если цифры расходятся с ожиданиями, начинать разбор удобнее с диалога.
