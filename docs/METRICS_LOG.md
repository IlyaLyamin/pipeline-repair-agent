# Что записывать для метрик

Для участника B. Агент пишет сырые числа в два файла JSONL. TPOT, процентили, суммы и долю верных починок по ним считает A, в логе их не нужно.

## Куда писать

- `runs/<run_id>/llm_calls.jsonl`: одна строка на каждый запрос к модели, пишет `llm.py`.
- `runs/<run_id>/incidents.jsonl`: одна строка на каждую поломку, пишет цикл агента, когда закончил с ней.

`run_id` один на весь прогон, например `2026-12-28_1500_7b`. Папка `runs/` в `.gitignore`, поэтому файлы прогона передаём друг другу отдельно.

Строку дописываем сразу, а не в конце прогона: если агент упадёт, данные сохранятся. Время везде в миллисекундах. Если значения нет, пишем `null`, а не 0.

## Запрос к модели: llm_calls.jsonl

| Поле | Что это | Откуда |
|---|---|---|
| `run_id` | прогон | аргумент запуска |
| `incident_id` | поломка, например `inc_06` | аргумент запуска |
| `iteration` | номер попытки починки, с 1 до 5 | цикл агента |
| `stage` | `diagnose` или `fix` | цикл агента |
| `model` | имя модели в Ollama | настройки |
| `num_ctx` | заданный размер контекста | настройки |
| `ttft_ms` | от отправки до первого куска ответа | свой таймер, нужен `stream=True` |
| `e2e_ms` | от отправки до конца ответа | свой таймер |
| `load_ms` | загрузка модели | `load_duration` / 1e6 |
| `prompt_eval_ms` | обработка входа | `prompt_eval_duration` / 1e6 |
| `eval_ms` | генерация ответа | `eval_duration` / 1e6 |
| `prompt_tokens` | токены на входе | `prompt_eval_count` |
| `output_tokens` | токены на выходе | `eval_count` |
| `done_reason` | `stop`, `length` (ответ обрезан по лимиту) или `repeat` (модель зациклилась, Ollama оборвала ответ) | `done_reason` |
| `context_tokens` | из чего состоит вход, см. ниже | `split_tokens` в `pipeline_repair/agent/simple.py` |
| `valid_json` | ответ прошёл проверку схемой | Pydantic |
| `from_cache` | ответ взят из нашего кэша, модель не вызывалась | `llm.py` |
| `error` | текст ошибки или таймаута, иначе `null` | `llm.py` |

```json
{"run_id": "2026-12-28_1500_7b", "incident_id": "inc_06", "iteration": 1, "stage": "fix", "model": "qwen2.5-coder:7b", "num_ctx": 8192, "ttft_ms": 2100.0, "e2e_ms": 14300.0, "load_ms": 40.0, "prompt_eval_ms": 1900.0, "eval_ms": 12100.0, "prompt_tokens": 1850, "output_tokens": 160, "done_reason": "stop", "context_tokens": {"rules": 250, "log": 230, "report": 10, "schema": 20, "code": 540, "memory": 800}, "valid_json": true, "from_cache": false, "error": null}
```

Числа в примерах придуманы.

## Поломка: incidents.jsonl

| Поле | Что это |
|---|---|
| `run_id`, `incident_id`, `model` | как выше |
| `outcome` | `fixed`: последний отчёт с `visible_pass=True`; `escalated`: агент решил не чинить; `gave_up`: кончились попытки; `error`: агент сам упал |
| `iterations` | сколько было попыток починки, максимум 5. Повтор патча тоже тратит попытку |
| `repeats` | сколько раз модель прислала патч, который уже был |
| `e2e_ms` | от получения поломки до итога |
| `verify_ms` | сколько из этого заняли все вызовы `verify()` |
| `stage_ms` | `VerifierReport.stage_ms` после каждой попытки, в том же порядке, что `failed_stages` |
| `category` | `Diagnosis.category` последнего диагноза |
| `failed_stages` | `VerifierReport.failed_stage` после каждой попытки по порядку, `null` значит, что проверки прошли |
| `patch` | последний `Patch` целиком или `null` |

```json
{"run_id": "2026-12-28_1500_7b", "incident_id": "inc_06", "model": "qwen2.5-coder:7b", "outcome": "fixed", "iterations": 2, "repeats": 0, "e2e_ms": 52000.0, "verify_ms": 9000.0, "category": "type_format", "failed_stages": ["run", null], "stage_ms": [{"policy": 0.2, "apply": 15.0, "lint": 60.0, "prepare": 250.0, "run": 1900.0}, {"policy": 0.2, "apply": 15.0, "lint": 60.0, "prepare": 250.0, "run": 2100.0, "tests": 1800.0, "checks": 2.0}], "patch": {"edits": [{"file": "pipeline/stg_items.py", "search": "...", "replace": "..."}], "rationale": "..."}}
```

`patch` обязателен: по нему A проверяет скрытые хеши и отличает верную починку от ложной. `fixed` значит только, что прошли видимые проверки.

## Память и повторы

Условия одинаковые для обоих агентов, иначе их нельзя сравнивать:

- **Не больше 5 попыток** на поломку.
- **Память.** В каждый запрос после первого кладём все прошлые правки по этой поломке и их результат: этап, на котором патч упал, отклонения и две главные строки ошибки. Полный текст ошибки только у последней попытки. Между поломками память не переносим.
- **Повтор патча не проверяем.** Если правки точно такие же, как в прошлой попытке, `verify()` не вызываем, а модели сообщаем, что это повтор. Попытка при этом потрачена, `repeats` растёт на 1. В `failed_stages` и `stage_ms` повтор не пишем: там только настоящие вызовы `verify()`.

Рабочий пример: `Attempt`, `find_repeat` и `describe_attempts` в `pipeline_repair/agent/simple.py`.

## Из чего состоит вход: context_tokens

| Ключ | Что это |
|---|---|
| `rules` | инструкция |
| `log` | текст ошибки исходной поломки |
| `report` | упавший этап и отклонения статистики |
| `schema` | сравнение схем |
| `code` | код пайплайна |
| `memory` | прошлые попытки вместе с их ошибками |

Это оценка: Ollama сообщает только общее число `prompt_tokens`, и мы делим его пропорционально длине текста. Место под ответ и свободное место считает `experiments/metrics.py`. Если поля нет, в отчёте будет «нет данных».

Полная переписка лежит в `runs/<run_id>/dialogs/<поломка>.md`.

## Время этапов проверки

`verify()` сам замеряет свои этапы и кладёт их в `report.stage_ms` (миллисекунды): `policy`, `apply`, `lint`, `prepare` (копирование кода и CSV), `run`, `tests`, `checks`. Этапа, до которого проверка не дошла, в словаре нет.

- Агент переписывает словарь в `incidents.jsonl`: `stage_ms.append(report.stage_ms)` после каждого вызова `verify()`.
- Модели эти числа не нужны. Поле исключено из `model_dump()` и `model_dump_json()`, поэтому само в промпт не попадёт. По той же причине в лог его надо брать как `report.stage_ms`, а не из `report.model_dump()`.
- `verify_ms` агент по-прежнему замеряет сам вокруг `verify()`. Он чуть больше суммы этапов: сюда входит удаление временной папки.

## Как получить числа из Ollama

```python
import time

import ollama


def ms(nanoseconds: int | None) -> float | None:
    return None if nanoseconds is None else nanoseconds / 1e6


def timed_chat(model: str, messages: list[dict], num_ctx: int, **kwargs) -> tuple[str, dict]:
    # Рассуждения съедают лимит ответа, поэтому отключаем их у моделей, которые их умеют.
    think = False if "thinking" in (ollama.show(model).capabilities or []) else None
    start = time.perf_counter()
    first = None
    parts = []
    for chunk in ollama.chat(
        model=model,
        messages=messages,
        stream=True,
        think=think,
        options={"temperature": 0, "num_ctx": num_ctx},
        **kwargs,
    ):
        if first is None and chunk.message.content:
            first = time.perf_counter()
        parts.append(chunk.message.content or "")
    end = time.perf_counter()
    # Счётчики приходят только в последнем куске.
    numbers = {
        "ttft_ms": None if first is None else (first - start) * 1000,
        "e2e_ms": (end - start) * 1000,
        "load_ms": ms(chunk.load_duration),
        "prompt_eval_ms": ms(chunk.prompt_eval_duration),
        "eval_ms": ms(chunk.eval_duration),
        "prompt_tokens": chunk.prompt_eval_count,
        "output_tokens": chunk.eval_count,
        "done_reason": chunk.done_reason,
    }
    return "".join(parts), numbers
```

Схему ответа можно передать как `format=Patch.model_json_schema()`.

## Что важно не испортить

- **`num_ctx` задаём всегда явно.** Иначе Ollama возьмёт своё значение, а лишний текст может обрезать без ошибки. Если `prompt_tokens + output_tokens` близко к `num_ctx`, часть входа могла потеряться.
- **Рассуждения отключаем** (`think=False`) у моделей, которые их умеют, например qwen4 и flint-1.1. Рассуждения тоже тратят `num_predict`: при лимите 800 токенов ответ может не поместиться. Условие одинаковое для обоих агентов, иначе их нельзя сравнивать. Моделям без рассуждений (qwen2.5-coder) передаём `None`. Рабочий пример: `can_think` в `pipeline_repair/agent/simple.py`.
- **Перед прогоном один раз прогреваем модель** любым запросом и в лог его не пишем. Первый вызов 7B на ноутбуке A занял 97 секунд вместо 8.
- **Прогон для измерений делаем без нашего кэша ответов.** Если ответ всё же взят из кэша, `from_cache=true`, а поля времени и токенов `null`.
- **Неудачные запросы тоже пишем**: невалидный JSON, таймаут, ошибку. Иначе цифры будут лучше, чем на самом деле.
- **Повтор из-за невалидного JSON** это новая строка с тем же `iteration`.

## Сеть и накладные расходы

Если Ollama на другом компьютере, часть времени запроса уходит на сеть. Отдельного поля для этого нет, `experiments/metrics.py` считает сам: `e2e_ms - (load_ms + prompt_eval_ms + eval_ms)`. Сюда же попадают мелкие расходы самой Ollama, на локальной модели это около 0,03 с на запрос. Поэтому все четыре поля должны быть заполнены.

## Железо

Память, видеопамять и долю модели на GPU измеряет A отдельным скриптом, агенту их писать не нужно.

## Как подключить агента к прогону

`experiments/run_eval.py` запускает любого агента, если в его модуле есть:

- `solve(incident: Path, run_dir: Path, model: str) -> None`: чинит одну поломку из папки `incident` и дописывает строки в `run_dir/llm_calls.jsonl` и `run_dir/incidents.jsonl`;
- `NUM_CTX`: размер контекста, с ним скрипт прогревает модель.

Рабочий пример: `pipeline_repair/agent/simple.py`. Запуск своего агента: `python experiments/run_eval.py --agent pipeline_repair.agent.<модуль> --model qwen2.5-coder:7b --run-id <имя>`.

| Параметр | Что делает |
|---|---|
| `--incidents` | какие поломки брать: `dev` (по умолчанию), `test` или список, например `inc_01 inc_06` |
| `--experiment` | папка в `experiments/` для логов и отчёта, по умолчанию `run-id`. Прогоны с одним именем попадают в общий отчёт, не больше 4. Проба на отдельных поломках сохраняется туда, только если параметр задан |
| `--gpu-ssh` | параметры ssh для сервера с Ollama, например `"-p <порт> root@<адрес>"`. По ним в `hardware.json` попадает видеокарта сервера. Если задан `OLLAMA_HOST`, а этого параметра нет, в `gpu` будет `null` |

Адрес удалённой Ollama задаём переменной среды `OLLAMA_HOST`.

После прогона отчёт появляется в `experiments/<имя>/report`. Прогоны на тестовых поломках лежат отдельно, в `experiments/<имя>/test`: эта папка закрыта от git.
