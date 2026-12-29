"""Простой агент: запасной вариант и точка сравнения для основного агента.

Один запрос к модели на попытку: она сразу называет причину и предлагает патч.
Патч проверяет Verifier. Если проверка не прошла, модель пробует ещё раз, всего до
MAX_ITERATIONS раз. Сама модель ничего не помнит, поэтому в каждый новый запрос кладём память:
все прошлые правки по этой поломке и к чему они привели. Повтор прошлого патча не проверяем.
Логи пишутся в формате docs/METRICS_LOG.md, переписка с моделью в dialogs/<поломка>.md.
"""

import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import ollama
from pydantic import BaseModel, Field, ValidationError

from pipeline_repair.agent.schemas import (
    Category,
    CodeEdit,
    CodePatch,
    Edit,
    VerifierReport,
)
from pipeline_repair.profiler.schema_diff import compare_headers
from pipeline_repair.sandbox.policy import PROTECTED
from pipeline_repair.sandbox.project import Project, load_project, read_headers
from pipeline_repair.sandbox.verifier import verify

MAX_ITERATIONS = 5
NUM_CTX = 8192
MAX_OUTPUT_TOKENS = 800
TIMEOUT = 300  # секунд на один запрос к модели

SYSTEM = """You repair a broken data pipeline: Python steps that run DuckDB SQL.
Find the root cause and fix the code. The source CSV files cannot be changed.

Answer with JSON:
- reason: one short sentence, the root cause.
- category: schema_drift, type_format, nulls, join_fanout, filter_time, silent_logic or unrecoverable.
- can_fix: false only if the needed data is lost and no code change can bring it back.
- edits: replacements in the code. Empty list if can_fix is false.

Rules for edits:
- file: a path from the prompt, for example pipeline/stg_items.py.
- search: a fragment copied exactly from that file. It must occur in the file exactly once,
  so copy a whole expression or line, not a single word.
- replace: the new text for this fragment. It must differ from search.
- Keep output column names and types the same: later steps depend on them.
- Never invent values for lost data. Set can_fix to false instead."""


class Answer(BaseModel):
    """Ответ модели. По этой схеме Ollama ограничивает генерацию."""

    reason: str
    category: Category
    can_fix: bool
    edits: list[Edit] = Field(max_length=5)


class ProjectAnswer(Answer):
    """То же для пайплайна из приложения: имена файлов там любые."""

    edits: list[CodeEdit] = Field(max_length=5)


@dataclass
class Attempt:
    """Одна неудачная попытка: что модель предложила и к чему это привело."""

    edits: list[CodeEdit]
    result: str  # полный текст ошибки
    brief: str  # только главное из ошибки
    repeat_of: int | None = None  # номер попытки, где этот патч уже был


def solve(
    incident: Path,
    run_dir: Path,
    model: str,
    on_event: Callable[..., None] = lambda kind, **data: None,
) -> None:
    """Починить одну поломку и дописать строки в llm_calls.jsonl и incidents.jsonl.

    on_event вызывается на каждом шаге, по нему приложение показывает работу агента.
    """
    start = time.perf_counter()
    project = load_project(incident)
    system = system_prompt(project)
    schema = ProjectAnswer if project else Answer
    task = describe(incident)
    dialog = run_dir / "dialogs" / f"{incident.name}.md"
    dialog.parent.mkdir(exist_ok=True)
    # Файл начинаем заново: после прерванного прогона в нём мог остаться старый текст.
    dialog.write_text(f"# {incident.name}, {model}\n", encoding="utf-8")

    attempts: list[Attempt] = []  # память, у каждой поломки своя
    outcome, category, patch = "gave_up", None, None
    reports: list[VerifierReport] = []
    verify_ms = 0.0

    for iteration in range(1, MAX_ITERATIONS + 1):
        call = {
            "run_id": run_dir.name,
            "incident_id": incident.name,
            "iteration": iteration,
            "stage": "fix",
            "model": model,
            "num_ctx": NUM_CTX,
        }
        memory = [("memory", describe_attempts(attempts))] if attempts else []
        write_request(dialog, iteration, system, task, memory)
        on_event("ask", iteration=iteration)
        text, answer, problem = ask(model, system, task + memory, call, run_dir, schema)
        write_text(dialog, "Модель ответила", text)
        if answer is None or (answer.can_fix and not answer.edits):
            problem = problem or "can_fix is true, but edits is empty."
            attempts.append(Attempt([], problem, problem))
            on_event("bad_answer", iteration=iteration, problem=problem)
            continue
        category = answer.category
        on_event("answer", iteration=iteration, **answer.model_dump())
        if not answer.can_fix:
            outcome = "escalated"
            break
        patch = CodePatch(edits=answer.edits, rationale=answer.reason[:300])
        earlier = find_repeat(attempts, answer.edits)
        if earlier:
            first = attempts[earlier - 1]
            attempts.append(Attempt(answer.edits, first.result, first.brief, earlier))
            on_event("repeat", iteration=iteration, repeat_of=earlier)
            continue
        verify_start = time.perf_counter()
        report = verify(incident, patch)
        verify_ms += (time.perf_counter() - verify_start) * 1000
        reports.append(report)
        on_event(
            "verified", iteration=iteration, report=report.model_dump(), stage_ms=report.stage_ms
        )
        if report.visible_pass:
            outcome = "fixed"
            break
        attempts.append(Attempt(answer.edits, describe_report(report), describe_briefly(report)))

    repeats = sum(attempt.repeat_of is not None for attempt in attempts)
    append_line(
        run_dir / "incidents.jsonl",
        {
            "run_id": run_dir.name,
            "incident_id": incident.name,
            "model": model,
            "outcome": outcome,
            "iterations": iteration,
            "repeats": repeats,
            "e2e_ms": (time.perf_counter() - start) * 1000,
            "verify_ms": verify_ms,
            "category": category,
            "failed_stages": [report.failed_stage for report in reports],
            "stage_ms": [report.stage_ms for report in reports],
            "patch": patch.model_dump() if patch else None,
        },
    )
    write_text(dialog, "Итог", f"{outcome}, попыток: {iteration}, повторов: {repeats}")


def system_prompt(project: Project | None) -> str:
    """Инструкция одна для всех, меняется только пример пути к файлу."""
    if not project or not project.settings.editable:
        return SYSTEM
    return SYSTEM.replace("pipeline/stg_items.py", project.settings.editable[0])


def source_changes(incident: Path, project: Project | None) -> list[dict] | None:
    """Как изменились колонки исходных CSV. None, если удачного запуска ещё не было."""
    if not project:
        from chaos.checks import find_schema_changes

        return find_schema_changes(incident / "data")
    if not project.norm.headers:
        return None
    return compare_headers(project.norm.headers, read_headers(incident / "broken"))


def code_files(incident: Path, project: Project | None) -> list[str]:
    """Файлы, которые модель видит и может менять."""
    broken = incident / "broken"
    if not project:
        paths = sorted((broken / "pipeline").glob("*.py"))
        files = [path.relative_to(broken).as_posix() for path in paths]
        return [file for file in files if file not in PROTECTED]
    settings = project.settings
    # Отдельные скрипты друг от друга не зависят: соседние задачи модели только мешают.
    others = set(settings.files) - set(project.files) if settings.mode == "separate" else set()
    return [f for f in settings.editable if f not in others and (broken / f).is_file()]


def describe(incident: Path) -> list[tuple[str, str]]:
    """Всё, что модель узнаёт о поломке. Куски подписаны, чтобы посчитать их долю в контексте."""
    project = load_project(incident)
    report = VerifierReport.model_validate_json(
        (incident / "report.json").read_text(encoding="utf-8")
    )
    parts = [("report", "# What is wrong"), *report_parts(report)]
    found = source_changes(incident, project)
    changes = [
        f"{c['table']}: missing {c['missing'] or 'none'}, new {c['added'] or 'none'}"
        for c in found or []
    ]
    if found is None:
        changes = ["unknown, there was no healthy run yet"]
    title = "# Source columns compared with the last healthy run"
    parts.append(("schema", "\n".join([title, *(changes or ["no changes"])])))
    parts.append(("code", "# Code"))
    for file in code_files(incident, project):
        code = (incident / "broken" / file).read_text(encoding="utf-8")
        parts.append(("code", f"## {file}\n```python\n{code}```"))
    return parts


def report_parts(report: VerifierReport) -> list[tuple[str, str]]:
    """Отчёт проверки по кускам: report это этап и отклонения, log это текст ошибки."""
    parts = [("report", f"Failed stage: {report.failed_stage}")]
    parts += [("report", violation) for violation in report.policy_violations]
    if report.error_excerpt:
        parts.append(("log", report.error_excerpt))
    for a in report.anomalies:
        column = f".{a.column}" if a.column else ""
        line = f"{a.table}{column} {a.metric}: normally about {a.baseline}, now {a.current}"
        parts.append(("report", line))
    return parts


def describe_report(report: VerifierReport) -> str:
    return "\n".join(text for _, text in report_parts(report))


def describe_briefly(report: VerifierReport) -> str:
    """То же, но от текста ошибки остаются две главные строки."""
    lines = [line.strip() for line in report.error_excerpt.splitlines() if line.strip()]
    key = [line for line in lines if "Error" in line] or lines
    rest = [text for part, text in report_parts(report) if part != "log"]
    return "\n".join([*rest, *key[-2:]])


def find_repeat(attempts: list[Attempt], edits: list[CodeEdit]) -> int | None:
    """Номер попытки с точно такими же правками. Порядок правок не важен."""

    def key(items: list[CodeEdit]) -> set[tuple[str, str, str]]:
        return {(e.file, e.search.strip(), e.replace.strip()) for e in items}

    for number, attempt in enumerate(attempts, 1):
        if attempt.edits and key(attempt.edits) == key(edits):
            return number
    return None


def describe_attempts(attempts: list[Attempt]) -> str:
    """Память для модели: все прошлые правки и их результат. Полная ошибка только у последней."""
    lines = ["# Your earlier attempts. All of them failed, the code is back to its original state."]
    for number, attempt in enumerate(attempts, 1):
        lines.append(f"## Attempt {number}")
        if attempt.repeat_of:
            lines.append(f"The same patch as in attempt {attempt.repeat_of}, not checked again.")
        else:
            for edit in attempt.edits:
                lines.append(f"In {edit.file} replaced:\n{edit.search}\nwith:\n{edit.replace}")
        last = number == len(attempts)
        lines.append("Result: " + (attempt.result if last else attempt.brief))
    lines.append("\nSend a different, complete fix. Do not repeat any patch from this list.")
    return "\n".join(lines)


def ask(
    model: str,
    system: str,
    parts: list[tuple[str, str]],
    call: dict,
    run_dir: Path,
    schema: type[Answer],
) -> tuple[str, Answer | None, str]:
    """Один запрос к модели с записью в лог. Возвращает текст, разобранный ответ и ошибку."""
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": "\n".join(text for _, text in parts)},
    ]
    try:
        text, numbers = timed_chat(model, messages, schema)
    except Exception as error:
        append_line(run_dir / "llm_calls.jsonl", {**call, **NO_NUMBERS, "error": repr(error)})
        raise
    answer, problem = None, ""
    try:
        answer = schema.model_validate_json(text)
    except ValidationError as error:
        details = [f"{e['loc']}: {e['msg']}" for e in error.errors()]
        problem = "The answer does not match the format.\n" + "\n".join(details)
    append_line(
        run_dir / "llm_calls.jsonl",
        {
            **call,
            **numbers,
            "context_tokens": split_tokens(system, parts, numbers["prompt_tokens"]),
            "valid_json": answer is not None,
            "from_cache": False,
            "error": None,
        },
    )
    return text, answer, problem


def split_tokens(
    system: str, parts: list[tuple[str, str]], total: int | None
) -> dict[str, int] | None:
    """Оценка: сколько токенов входа занял каждый кусок.

    Ollama сообщает только общее число, поэтому делим его пропорционально длине текста.
    """
    if total is None:
        return None
    sizes = {"rules": len(system), "log": 0, "report": 0, "schema": 0, "code": 0, "memory": 0}
    for name, text in parts:
        sizes[name] += len(text)
    length = sum(sizes.values())
    return {name: round(total * size / length) for name, size in sizes.items()}


NO_NUMBERS = {
    "ttft_ms": None,
    "e2e_ms": None,
    "load_ms": None,
    "prompt_eval_ms": None,
    "eval_ms": None,
    "prompt_tokens": None,
    "output_tokens": None,
    "done_reason": None,
    "context_tokens": None,
    "valid_json": False,
    "from_cache": False,
}


@lru_cache
def can_think(model: str) -> bool:
    return "thinking" in (ollama.show(model).capabilities or [])


def timed_chat(model: str, messages: list[dict], schema: type[Answer]) -> tuple[str, dict]:
    """Запрос к Ollama с замером времени. Ответ читаем по кускам, чтобы поймать первый токен."""
    client = ollama.Client(timeout=TIMEOUT)
    # Рассуждения съели бы лимит MAX_OUTPUT_TOKENS, и ответа бы не было.
    think = False if can_think(model) else None
    start = time.perf_counter()
    first = None
    parts = []
    for chunk in client.chat(
        model=model,
        messages=messages,
        stream=True,
        format=schema.model_json_schema(),
        think=think,
        options={"temperature": 0, "num_ctx": NUM_CTX, "num_predict": MAX_OUTPUT_TOKENS},
        keep_alive="30m",
    ):
        if first is None and chunk.message.content:
            first = time.perf_counter()
        parts.append(chunk.message.content or "")
    end = time.perf_counter()
    # Счётчики приходят только в последнем куске, время в наносекундах.
    numbers = {
        "ttft_ms": None if first is None else (first - start) * 1000,
        "e2e_ms": (end - start) * 1000,
        "load_ms": (chunk.load_duration or 0) / 1e6,
        "prompt_eval_ms": (chunk.prompt_eval_duration or 0) / 1e6,
        "eval_ms": (chunk.eval_duration or 0) / 1e6,
        "prompt_tokens": chunk.prompt_eval_count,
        "output_tokens": chunk.eval_count,
        "done_reason": chunk.done_reason,
    }
    return "".join(parts), numbers


def append_line(path: Path, record: dict) -> None:
    with open(path, "a", encoding="utf-8") as file:
        file.write(json.dumps(record, ensure_ascii=False) + "\n")


def write_text(path: Path, title: str, text: str) -> None:
    # Четыре кавычки: внутри запроса уже есть блоки кода с тремя.
    with open(path, "a", encoding="utf-8") as file:
        file.write(f"\n## {title}\n\n````text\n{text}\n````\n")


def write_request(path: Path, iteration: int, system: str, task: list, memory: list) -> None:
    """Записать запрос для чтения. Инструкция и поломка не меняются, их пишем один раз."""
    with open(path, "a", encoding="utf-8") as file:
        file.write(f"\n# Попытка {iteration}\n")
        if iteration > 1:
            file.write("\nИнструкция и описание поломки те же, что в попытке 1.\n")
    if iteration == 1:
        write_text(path, "Инструкция", system)
        write_text(path, "Описание поломки", "\n".join(text for _, text in task))
    for _, text in memory:
        write_text(path, "Память о прошлых попытках", text)
