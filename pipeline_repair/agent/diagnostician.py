"""Диагноз с grounding: модель предлагает версию, проверка отбрасывает выдумки.

Grounding здесь в том, что файл существует в сломанной копии, строки попадают
в файл, а менять разрешено только незащищённые шаги. Если ответ не прошёл,
берём диагноз из Triage: он построен по логу и не может указывать в пустоту.
"""

from pipeline_repair.agent.context import (
    Context,
    allowed_files,
    diagnose_messages,
    file_lines,
)
from pipeline_repair.agent.llm import JsonLLM
from pipeline_repair.agent.schemas import Diagnosis
from pipeline_repair.sandbox.project import Project

PROTECTED = "pipeline/load_sources.py"
ROOT_NOTE = "Ответ не прошёл проверку"


def normalize_file(value: str | None, project: Project | None = None) -> str | None:
    """Привести путь модели к имени файла: pipeline/<имя>.py или путь от папки проекта."""
    if not value:
        return None
    path = value.strip().replace("\\", "/")
    for prefix in ("./", "target/", "broken/"):
        while path.startswith(prefix):
            path = path[len(prefix):]
    if "/" not in path and not project:
        path = f"pipeline/{path}"
    return path


def check(diagnosis: Diagnosis, context: Context) -> str:
    """Пустая строка: диагноз можно использовать. Иначе текст, что не сошлось."""
    if not diagnosis.recoverable:
        return ""
    file = normalize_file(diagnosis.file, context.project)
    if file is None or file not in context.code:
        return f"{ROOT_NOTE}: файла {diagnosis.file} нет в пайплайне"
    allowed = allowed_files(context)
    if (allowed and file not in allowed) or (not allowed and file == PROTECTED):
        return f"{ROOT_NOTE}: {file} менять нельзя, ищи причину в другом шаге"
    total = file_lines(context.incident, file)
    last = diagnosis.line_end or diagnosis.line_start or 0
    if last > total:
        return f"{ROOT_NOTE}: в файле {file} только {total} строк, а указана {last}"
    return ""


def from_triage(context: Context) -> Diagnosis | None:
    """Диагноз без модели: класс из Triage, строки — из лога или весь файл."""
    candidates = context.triage.class_candidates
    if not candidates:
        return None
    category = candidates[0]
    file = normalize_file(context.triage.file, context.project)
    if category == "unrecoverable" or file not in context.code:
        return Diagnosis(
            category="unrecoverable" if category == "unrecoverable" else category,
            root_cause=_cause(context),
            confidence=0.2,
            recoverable=False,
        )
    total = file_lines(context.incident, file) or 1
    line = context.triage.line if context.triage.line and context.triage.line <= total else 1
    return Diagnosis(
        category=category,
        file=file,
        line_start=line,
        line_end=line,
        root_cause=_cause(context),
        confidence=0.2,
        recoverable=category != "unrecoverable",
    )


def _cause(context: Context) -> str:
    triage = context.triage
    where = triage.step or "неизвестный шаг"
    return f"{triage.exception_type} на шаге {where}"[:300]


def diagnose(
    context: Context,
    llm: JsonLLM,
    iteration: int = 1,
    memory: str = "",
    avoid: tuple[str, ...] = (),
) -> tuple[Diagnosis | None, str, list[dict]]:
    """Спросить модель и проверить ответ. Возвращает диагноз, замечание и промпт."""
    messages, parts = diagnose_messages(context)
    note = ""
    if memory:
        note = "Прошлые попытки не помогли, версия могла быть неверной.\n" + memory
    if avoid:
        note += f"\nВерсии {', '.join(avoid)} уже не подтвердились: выбери другую."
    if note:
        messages[0]["content"] = messages[0]["content"] + "\n\n" + note
        parts = {**parts, "memory": note}

    answer, _ = llm.ask(
        Diagnosis,
        messages,
        incident_id=context.incident.name,
        iteration=iteration,
        stage="diagnose",
        parts=parts,
    )
    if answer is None:
        return from_triage(context), "модель не вернула валидный JSON", messages
    problem = check(answer, context)
    if problem:
        return from_triage(context), problem, messages
    return answer.model_copy(update={"file": normalize_file(answer.file, context.project)}), "", messages
