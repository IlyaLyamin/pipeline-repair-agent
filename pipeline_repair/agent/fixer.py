"""Патч по готовому диагнозу: один запрос к модели на попытку."""

from pipeline_repair.agent.context import (
    Context,
    allowed_files,
    fix_messages,
    focus_files,
)
from pipeline_repair.agent.llm import JsonLLM
from pipeline_repair.agent.memory import Attempt, describe_attempts, memory_files
from pipeline_repair.agent.schemas import CodePatch, Diagnosis, Patch


def propose(
    diagnosis: Diagnosis,
    context: Context,
    attempts: list[Attempt],
    llm: JsonLLM,
    iteration: int,
    files: list[str] | None = None,
) -> tuple[CodePatch | None, list[dict], dict]:
    """Предложить патч. Возвращает патч или None, промпт и метаданные вызова."""
    files = files or focus_files(context, diagnosis, memory_files(attempts))
    # Код шагов короткий: фиксеру отдаём весь пайплайн, иначе слабая модель правит
    # не тот файл. Загрузку данных не показываем, её всё равно нельзя править.
    editable = allowed_files(context) or [
        name for name in context.code if not name.endswith("load_sources.py")
    ]
    files = [*files, *(name for name in editable if name not in files)]
    messages, parts = fix_messages(diagnosis, context, describe_attempts(attempts), files)
    # В приложении имена файлов любые: путь проверяет политика, а не схема ответа.
    answer_cls = CodePatch if context.project else Patch
    patch, meta = llm.ask(
        answer_cls,
        messages,
        incident_id=context.incident.name,
        iteration=iteration,
        stage="fix",
        parts=parts,
    )
    return patch, messages, meta
