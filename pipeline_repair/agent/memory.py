"""Память попыток: что уже предлагали и чем это кончилось.

Правила из docs/METRICS_LOG.md: все правки и итог каждой попытки, полный текст
ошибки только у последней. Между поломками память не переносим.
"""

import json
from dataclasses import dataclass, field

from pipeline_repair.agent.schemas import Patch

MAX_ATTEMPTS = 5


@dataclass
class Attempt:
    """Одна попытка починки: что предложили и чем она кончилась."""

    patch: Patch | None  # None: модель не вернула валидный JSON
    failed_stage: str | None
    error: str = ""
    anomalies: list[dict] = field(default_factory=list)
    stage_ms: dict[str, float] = field(default_factory=dict)


def signature(patch: Patch) -> list[tuple[str, str, str]]:
    return [(edit.file, edit.search, edit.replace) for edit in patch.edits]


def find_repeat(attempts: list[Attempt], patch: Patch) -> int | None:
    """Номер попытки с точно таким же патчем. Тогда verify() не зовём, попытка сгорает."""
    for number, attempt in enumerate(attempts, 1):
        if attempt.patch is not None and signature(attempt.patch) == signature(patch):
            return number
    return None


def memory_files(attempts: list[Attempt]) -> list[str]:
    """Файлы, которые агент уже правил: их код нужен в следующем промпте."""
    found: list[str] = []
    for attempt in attempts:
        for edit in attempt.patch.edits if attempt.patch else []:
            if edit.file not in found:
                found.append(edit.file)
    return found


def describe_attempts(attempts: list[Attempt]) -> str:
    """Память для промпта: все прошлые правки и их итог, полный текст ошибки только у последней."""
    if not attempts:
        return ""
    lines = ["Прошлые попытки по этой же поломке."]
    for number, attempt in enumerate(attempts, 1):
        if attempt.patch is None:
            lines.append(f"Попытка {number}. Ответ модели не был валидным JSON.")
            continue
        edits = "; ".join(
            f"{edit.file}: {edit.search!r} -> {edit.replace!r}" for edit in attempt.patch.edits
        )
        stage = attempt.failed_stage or "проверки прошли"
        lines.append(f"Попытка {number}. Правки: {edits}")
        lines.append(f"  Итог: {stage}.")
        if attempt.anomalies:
            lines.append(f"  Отклонения: {json.dumps(attempt.anomalies, ensure_ascii=False)}")
        if attempt.error:
            text = attempt.error if number == len(attempts) else attempt.error.splitlines()[0][:200]
            lines.append(f"  Ошибка: {text}")
    lines.append("Не повторяй те же правки. Предложи другой вариант.")
    return "\n".join(lines)
