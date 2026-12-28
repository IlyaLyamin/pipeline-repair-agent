# План и статус зоны B

## Готово

| Что | Файл | Проверка |
|---|---|---|
| Контракты данных | `agent/schemas.py` | в `main`, используется в `chaos/operators.py` и `sandbox/runner.py` |
| Клиент Ollama + метрики | `agent/llm.py` | стрим, `context_tokens`, кэш выключен, схема в `format` |
| Разбор инцидента без LLM | `agent/triage.py` | регулярка A, шаг из `pipeline.yaml`, тихие поломки |
| Подмена модели для тестов | `agent/fake_llm.py` | `schema` пятым аргументом |
| Память попыток | `agent/memory.py` | все правки и итог, полный текст ошибки только у последней |
| Базовая линия A0 | `agent/simple.py` | один промпт на попытку, без триажа |
| Контекст | `agent/context.py` | пакет из триажа, отчёта, кода шагов и памяти |
| Промпты | `agent/prompts/diagnose.md`, `fix.md` | примеры на SQL, запрет `load_sources.py` словами |
| Диагноз | `agent/diagnostician.py` | grounding: файл и строки существуют, защищённый файл отклоняется |
| Патч | `agent/fixer.py` | промпт с диагнозом и памятью прошлых попыток |
| Оркестратор | `agent/orchestrator.py` | до 5 попыток, до 2 диагнозов, повторы, эскалация |
| Запуск руками | `agent/run.py` | `python -m agent.run --incidents inc_01 --run-id trial` |
| Демо без модели | `agent/demo.py` | `python -m agent.demo` |

Тесты: `python -m pytest agent/tests -q` → 109 passed (0,5 с, без Ollama и без данных).

## Как устроен цикл

1. `triage_from_incident()` — шаг, тип ошибки, строка, возможные классы. Без модели.
2. `context.load()` — лог, отчёт, код шагов, порядок шагов из `target/pipeline.yaml`.
3. `diagnostician.diagnose()` — `Diagnosis` от модели, затем grounding. Если ответ
   указывает в несуществующий файл или за конец файла, берётся диагноз из триажа.
4. `fixer.propose()` — `Patch` с диагнозом, кодом и памятью прошлых попыток.
5. `verify(incident, patch)` — этапы `policy, apply, lint, run, tests, checks`.
6. Повтор патча не проверяем, попытка тратится, `repeats` растёт.
7. После двух неудач по одной версии — второй диагноз с памятью и списком
   отклонённых классов. Дальше только эскалация или лимит в пять попыток.
8. Строка в `incidents.jsonl` и полная расшифровка в `dialogs/<поломка>.md`.

Метрики пишутся по `docs/METRICS_LOG.md`: `llm_calls.jsonl` пишет `llm.py`,
`incidents.jsonl` пишет оркестратор, по строке сразу после поломки.

## Что осталось до заморозки

- [ ] фикстуры `run.log` и `report.json` для восьми dev-поломок (`fixtures/` пуста);
- [ ] `fixtures` нужны, чтобы прогнать `triage_from_incident()` на настоящих логах
      и проверить, что класс из `chaos/catalog.yaml` попадает в `class_candidates` 8/8;
- [ ] прогон с Ollama на трёх размерах модели (3b, 7b, 14b) и таблица в отчёте;
- [ ] `README.md` пустой, версию Python и запуск негде зафиксировать;
- [ ] `pytest.ini`: `testpaths = target/tests`, тесты `agent/tests` не подхватываются
      обычным `pytest`, запускаем явно.

## Границы, которые не нарушаем

- Агент не импортирует `chaos` (кроме `operators` в демо), `oracle`, не читает
  `baseline/stats.json` и `chaos/catalog.yaml`.
- Правки только в `pipeline/` внутри копии `broken/`, `load_sources.py` защищён.
- Промпты настраиваем только на восьми dev-поломках, 22 test не трогаем.
