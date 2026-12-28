"""Простейший агент: один промпт на попытку, без триажа и без контекста.

Это базовая линия A0 для experiments/run_eval.py. Требуемый интерфейс:
`solve(incident, run_dir, model)` и `NUM_CTX`. Метрики пишутся по docs/METRICS_LOG.md.
"""

import json
import time
from pathlib import Path

from agent.llm import NUM_CTX as DEFAULT_NUM_CTX
from agent.llm import JsonLLM, split_tokens
from agent.memory import MAX_ATTEMPTS, Attempt, describe_attempts, find_repeat
from agent.schemas import Patch, VerifierReport

NUM_CTX = DEFAULT_NUM_CTX
# split_tokens упомянут в docs/METRICS_LOG.md как часть этого модуля.
__all__ = ["MAX_ATTEMPTS", "NUM_CTX", "Attempt", "describe_attempts", "find_repeat", "solve", "split_tokens"]

RULES = """Ты чинишь сломанный пайплайн обработки данных.
Верни JSON с полями edits и rationale.
edits: от 1 до 5 правок, каждая с полями file, search, replace.
file: путь от корня пайплайна, например pipeline/stg_items.py.
search: дословный фрагмент текущего файла вместе с отступами, он должен встречаться ровно один раз.
replace: чем заменить. Пустая строка значит удалить фрагмент.
Шаги пайплайна написаны на SQL внутри con.execute, поэтому правь SQL, а не pandas.
Меняй только код шага. Данные не чини: если испортился источник, научи шаг понимать новый формат.
Файл pipeline/load_sources.py менять нельзя.
"""


def read_code(incident: Path) -> str:
    """Код всех шагов пайплайна из сломанной копии, с заголовками файлов."""
    root = incident / "broken" / "pipeline"
    chunks = []
    for path in sorted(root.glob("*.py")):
        chunks.append(f"=== pipeline/{path.name} ===\n{path.read_text(encoding='utf-8')}")
    return "\n\n".join(chunks)


def build_messages(incident: Path, attempts: list[Attempt]) -> tuple[list[dict], dict[str, str]]:
    """Промпт и его части: части нужны для context_tokens в метриках."""
    log_path = incident / "run.log"
    log = log_path.read_text(encoding="utf-8", errors="replace") if log_path.exists() else ""
    report_path = incident / "report.json"
    report_text = ""
    if report_path.exists():
        report = json.loads(report_path.read_text(encoding="utf-8"))
        report_text = json.dumps(
            {
                "failed_stage": report.get("failed_stage"),
                "error_excerpt": (report.get("error_excerpt") or "")[:1500],
                "anomalies": report.get("anomalies") or [],
            },
            ensure_ascii=False,
        )
    memory = describe_attempts(attempts)
    parts = {"rules": RULES, "log": log, "report": report_text, "code": read_code(incident), "memory": memory}
    content = "\n\n".join(
        [
            RULES,
            *(["Лог падения:\n" + log] if log else []),
            *(["Отчёт проверки:\n" + report_text] if report_text else []),
            *(["Память:\n" + memory] if memory else []),
            "Код пайплайна:\n" + parts["code"],
        ]
    )
    return [{"role": "user", "content": content}], parts


def solve(
    incident: Path,
    run_dir: Path,
    model: str,
    llm: JsonLLM | None = None,
    verify_fn=None,
) -> dict:
    """Починить одну поломку и дописать строку в incidents.jsonl. Возвращает эту строку."""
    incident, run_dir = Path(incident), Path(run_dir)
    # Импорт внутри функции: тестам с подменённой проверкой duckdb не нужен.
    verify_fn = verify_fn or _default_verify()
    llm = llm or JsonLLM(run_dir, run_dir.name, model=model)

    (run_dir / "dialogs").mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    verify_ms = 0.0
    attempts: list[Attempt] = []
    failed_stages: list[str | None] = []
    stage_ms: list[dict[str, float]] = []
    repeats = 0
    outcome = "gave_up"
    last_patch: Patch | None = None
    messages: list[dict] = []

    for iteration in range(1, MAX_ATTEMPTS + 1):
        messages, parts = build_messages(incident, attempts)
        patch, meta = llm.ask(
            Patch,
            messages,
            incident_id=incident.name,
            iteration=iteration,
            stage="fix",
            parts=parts,
        )
        if patch is None:
            attempts.append(Attempt(patch=None, failed_stage="invalid_json", error=meta.get("text", "")))
            continue
        last_patch = patch
        if find_repeat(attempts, patch):
            repeats += 1
            attempts.append(Attempt(patch=patch, failed_stage="repeat", error="такой патч уже был"))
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
                error=report.error_excerpt,
                anomalies=[anomaly.model_dump() for anomaly in report.anomalies],
                stage_ms=dict(report.stage_ms),
            )
        )
        if report.visible_pass:
            outcome = "fixed"
            break

    (run_dir / "dialogs" / f"{incident.name}.md").write_text(
        "\n\n---\n\n".join(message["content"] for message in messages), encoding="utf-8"
    )
    record = {
        "run_id": run_dir.name,
        "incident_id": incident.name,
        "model": llm.model if hasattr(llm, "model") else model,
        "outcome": outcome,
        "iterations": len(attempts),
        "repeats": repeats,
        "e2e_ms": round((time.perf_counter() - started) * 1000, 1),
        "verify_ms": round(verify_ms, 1),
        "stage_ms": stage_ms,
        "category": None,  # в простом агенте диагноза нет
        "failed_stages": failed_stages,
        "patch": last_patch.model_dump() if last_patch else None,
    }
    with (run_dir / "incidents.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def _default_verify():
    """Настоящий верификатор участника A. Импортируется по требованию: нужен duckdb."""
    from sandbox.verifier import verify

    return verify
