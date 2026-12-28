"""Простой агент: запасной вариант и точка сравнения для основного агента.

Один запрос к модели на попытку: она сразу называет причину и предлагает патч.
Патч проверяет Verifier. Если проверка не прошла, модель видит ошибку и пробует ещё раз,
всего до MAX_ITERATIONS раз. Логи пишутся в формате docs/METRICS_LOG.md.
"""

import json
import time
from pathlib import Path

import ollama
from pydantic import BaseModel, Field, ValidationError

from agent.schemas import Category, Edit, Patch, VerifierReport
from profiler.schema_diff import find_schema_changes
from sandbox.policy import PROTECTED
from sandbox.verifier import verify

MAX_ITERATIONS = 3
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


def solve(incident: Path, run_dir: Path, model: str) -> None:
    """Починить одну поломку и дописать строки в llm_calls.jsonl и incidents.jsonl."""
    start = time.perf_counter()
    task = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": describe(incident)},
    ]
    retry: list[dict] = []  # прошлый ответ и что с ним не так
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
        text, answer, problem = ask(model, task + retry, call, run_dir)
        if answer:
            category = answer.category
            if not answer.can_fix:
                outcome = "escalated"
                break
            if answer.edits:
                patch = Patch(edits=answer.edits, rationale=answer.reason[:300])
                verify_start = time.perf_counter()
                report = verify(incident, patch)
                verify_ms += (time.perf_counter() - verify_start) * 1000
                reports.append(report)
                if report.visible_pass:
                    outcome = "fixed"
                    break
                problem = "The patch was rejected.\n" + describe_report(report)
            else:
                problem = "can_fix is true, but edits is empty."
        retry = [
            {"role": "assistant", "content": text},
            {
                "role": "user",
                "content": f"{problem}\n\nThe code is back to its original state. "
                "Send a different, complete fix.",
            },
        ]

    append_line(
        run_dir / "incidents.jsonl",
        {
            "run_id": run_dir.name,
            "incident_id": incident.name,
            "model": model,
            "outcome": outcome,
            "iterations": iteration,
            "e2e_ms": (time.perf_counter() - start) * 1000,
            "verify_ms": verify_ms,
            "category": category,
            "failed_stages": [report.failed_stage for report in reports],
            "stage_ms": [report.stage_ms for report in reports],
            "patch": patch.model_dump() if patch else None,
        },
    )


def describe(incident: Path) -> str:
    """Всё, что модель узнаёт о поломке: ошибка, отклонения, схема и код."""
    report = VerifierReport.model_validate_json(
        (incident / "report.json").read_text(encoding="utf-8")
    )
    parts = ["# What is wrong", describe_report(report)]
    changes = find_schema_changes(incident / "data")
    parts.append("# Source columns compared with the last healthy run")
    parts += [
        f"{c['table']}: missing {c['missing'] or 'none'}, new {c['added'] or 'none'}"
        for c in changes
    ] or ["no changes"]
    parts.append("# Code")
    broken = incident / "broken"
    for path in sorted((broken / "pipeline").glob("*.py")):
        file = path.relative_to(broken).as_posix()
        if file not in PROTECTED:
            parts.append(f"## {file}\n```python\n{path.read_text(encoding='utf-8')}```")
    return "\n".join(parts)


def describe_report(report: VerifierReport) -> str:
    lines = [f"Failed stage: {report.failed_stage}"]
    lines += report.policy_violations
    if report.error_excerpt:
        lines.append(report.error_excerpt)
    for a in report.anomalies:
        column = f".{a.column}" if a.column else ""
        lines.append(f"{a.table}{column} {a.metric}: normally about {a.baseline}, now {a.current}")
    return "\n".join(lines)


def ask(
    model: str, messages: list[dict], call: dict, run_dir: Path
) -> tuple[str, Answer | None, str]:
    """Один запрос к модели с записью в лог. Возвращает текст, разобранный ответ и ошибку."""
    try:
        text, numbers = timed_chat(model, messages)
    except Exception as error:
        append_line(run_dir / "llm_calls.jsonl", {**call, **NO_NUMBERS, "error": repr(error)})
        raise
    answer, problem = None, ""
    try:
        answer = Answer.model_validate_json(text)
    except ValidationError as error:
        details = [f"{e['loc']}: {e['msg']}" for e in error.errors()]
        problem = "The answer does not match the format.\n" + "\n".join(details)
    append_line(
        run_dir / "llm_calls.jsonl",
        {**call, **numbers, "valid_json": answer is not None, "from_cache": False, "error": None},
    )
    return text, answer, problem


NO_NUMBERS = {
    "ttft_ms": None,
    "e2e_ms": None,
    "load_ms": None,
    "prompt_eval_ms": None,
    "eval_ms": None,
    "prompt_tokens": None,
    "output_tokens": None,
    "done_reason": None,
    "valid_json": False,
    "from_cache": False,
}


def timed_chat(model: str, messages: list[dict]) -> tuple[str, dict]:
    """Запрос к Ollama с замером времени. Ответ читаем по кускам, чтобы поймать первый токен."""
    client = ollama.Client(timeout=TIMEOUT)
    start = time.perf_counter()
    first = None
    parts = []
    for chunk in client.chat(
        model=model,
        messages=messages,
        stream=True,
        format=Answer.model_json_schema(),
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
