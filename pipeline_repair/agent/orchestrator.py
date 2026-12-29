"""Цикл агента: триаж, диагноз, патч, проверка, смена гипотезы, эскалация.

Интерфейс для experiments/run_eval.py: `solve(incident, run_dir, model)` и NUM_CTX.
Метрики пишутся по docs/METRICS_LOG.md: llm_calls.jsonl пишет llm.py, incidents.jsonl
пишет этот модуль, по строке на поломку.
"""

import json
import time
from collections.abc import Callable
from pathlib import Path

from pipeline_repair.agent.context import load
from pipeline_repair.agent.diagnostician import diagnose
from pipeline_repair.agent.fixer import propose
from pipeline_repair.agent.llm import NUM_CTX as DEFAULT_NUM_CTX
from pipeline_repair.agent.llm import JsonLLM
from pipeline_repair.agent.memory import (
    MAX_ATTEMPTS,
    Attempt,
    describe_attempts,
    find_repeat,
    memory_files,
)
from pipeline_repair.agent.schemas import Patch, VerifierReport

NUM_CTX = DEFAULT_NUM_CTX
# После двух неудачных патчей версия могла быть неверной: спрашиваем диагноз заново.
REDIAGNOSE_AFTER = 2
MAX_DIAGNOSES = 2


def solve(
    incident: Path,
    run_dir: Path,
    model: str,
    llm: JsonLLM | None = None,
    verify_fn=None,
    on_event: Callable[..., None] = lambda kind, **data: None,
) -> dict:
    """Починить одну поломку и дописать строку в incidents.jsonl. Возвращает эту строку.

    on_event зовём на каждом шаге: приложение рисует по нему ход работы, как в agent/simple.py.
    """
    incident, run_dir = Path(incident), Path(run_dir)
    # Импорт внутри функции: тестам с подменённой проверкой duckdb не нужен.
    verify_fn = verify_fn or _default_verify()
    llm = llm or JsonLLM(run_dir, run_dir.name, model=model)
    (run_dir / "dialogs").mkdir(parents=True, exist_ok=True)

    started = time.perf_counter()
    context = load(incident)
    attempts: list[Attempt] = []
    failed_stages: list[str | None] = []
    stage_ms: list[dict[str, float]] = []
    repeats = 0
    verify_ms = 0.0
    outcome = "gave_up"
    last_patch: Patch | None = None
    category = None
    rejected: list[str] = []
    dialog: list[str] = []

    for diagnosis_number in range(1, MAX_DIAGNOSES + 1):
        on_event("ask", iteration=len(attempts) + 1, stage="diagnose")
        diagnosis, note, messages = diagnose(
            context,
            llm,
            iteration=len(attempts) + 1,
            memory=describe_attempts(attempts),
            avoid=tuple(rejected),
        )
        dialog.append(_section(f"диагноз {diagnosis_number}", messages[0]["content"], note))
        on_event(
            "diagnosis",
            iteration=diagnosis_number,
            reason=diagnosis.root_cause if diagnosis else "Причину определить не удалось",
            category=diagnosis.category if diagnosis else None,
            can_fix=bool(diagnosis) and diagnosis.category != "unrecoverable",
        )
        if diagnosis is None:
            outcome = "escalated"
            break
        category = diagnosis.category
        # Сдаёмся сразу только на классе unrecoverable: слабые модели часто ставят
        # recoverable=false на исправимых поломках, и попытку стоит потратить.
        if not diagnosis.recoverable and diagnosis.category == "unrecoverable":
            outcome = "escalated"
            dialog.append("Починка невозможна правкой шага: эскалация.")
            break

        files = memory_files(attempts)
        solved = False
        start = len(attempts)
        while len(attempts) < MAX_ATTEMPTS:
            # Две попытки по одной версии не помогли: спрашиваем диагноз заново.
            if len(attempts) - start >= REDIAGNOSE_AFTER and diagnosis_number < MAX_DIAGNOSES:
                break
            iteration = len(attempts) + 1
            on_event("ask", iteration=iteration, stage="fix")
            patch, messages, meta = propose(
                diagnosis, context, attempts, llm, iteration, files
            )
            dialog.append(_section(f"попытка {iteration}", messages[0]["content"], ""))
            if patch is None:
                on_event("bad_answer", iteration=iteration, problem=meta.get("error") or meta.get("text", ""))
                attempts.append(
                    Attempt(patch=None, failed_stage="invalid_json", error=meta.get("text", ""))
                )
                continue
            last_patch = patch
            on_event(
                "answer",
                iteration=iteration,
                reason=patch.rationale or diagnosis.root_cause,
                category=category,
                can_fix=True,
                edits=[edit.model_dump() for edit in patch.edits],
            )
            earlier = find_repeat(attempts, patch)
            if earlier:
                repeats += 1
                on_event("repeat", iteration=iteration, repeat_of=earlier)
                attempts.append(
                    Attempt(patch=patch, failed_stage="repeat", error="такой патч уже был")
                )
                dialog.append("Повтор патча: verify() не вызывали, попытка потрачена.")
                continue

            before = time.perf_counter()
            report: VerifierReport = verify_fn(incident, patch)
            verify_ms += (time.perf_counter() - before) * 1000
            failed_stages.append(report.failed_stage)
            stage_ms.append(dict(report.stage_ms))
            attempts.append(
                Attempt(
                    patch=patch,
                    failed_stage=report.failed_stage,
                    # Нарушения правил тоже показываем модели, иначе она повторит ту же правку.
                    error="\n".join([*report.policy_violations, report.error_excerpt]).strip(),
                    anomalies=[anomaly.model_dump() for anomaly in report.anomalies],
                    stage_ms=dict(report.stage_ms),
                )
            )
            dialog.append(f"Итог проверки: {report.failed_stage or 'проверки прошли'}.")
            on_event(
                "verified", iteration=iteration, report=report.model_dump(), stage_ms=report.stage_ms
            )
            if report.visible_pass:
                outcome = "fixed"
                solved = True
                break

        if solved or len(attempts) >= MAX_ATTEMPTS:
            break
        rejected.append(diagnosis.category)

    (run_dir / "dialogs" / f"{incident.name}.md").write_text("\n\n".join(dialog), encoding="utf-8")
    record = {
        "run_id": run_dir.name,
        "incident_id": incident.name,
        "model": getattr(llm, "model", model),
        "outcome": outcome,
        "iterations": len(attempts),
        "repeats": repeats,
        "e2e_ms": round((time.perf_counter() - started) * 1000, 1),
        "verify_ms": round(verify_ms, 1),
        "stage_ms": stage_ms,
        "category": category,
        "failed_stages": failed_stages,
        "patch": last_patch.model_dump() if last_patch else None,
    }
    with (run_dir / "incidents.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def _section(title: str, text: str, note: str) -> str:
    """Раздел расшифровки прогона: что именно видела модель на этом шаге."""
    lines = [f"## {title}", "", text]
    if note:
        lines.append(f"\nЗамечание: {note}")
    return "\n".join(lines)


def _default_verify():
    """Настоящий верификатор участника A. Импортируется по требованию: нужен duckdb."""
    from pipeline_repair.sandbox.verifier import verify

    return verify
