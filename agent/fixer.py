"""Патч по готовому диагнозу: один запрос к модели на попытку."""

from agent.context import Context, fix_messages, focus_files
from agent.llm import JsonLLM
from agent.memory import Attempt, describe_attempts, memory_files
from agent.schemas import Diagnosis, Patch


def propose(
    diagnosis: Diagnosis,
    context: Context,
    attempts: list[Attempt],
    llm: JsonLLM,
    iteration: int,
    files: list[str] | None = None,
) -> tuple[Patch | None, list[dict], dict]:
    """Предложить патч. Возвращает патч или None, промпт и метаданные вызова."""
    files = files or focus_files(context, diagnosis, memory_files(attempts))
    messages, parts = fix_messages(diagnosis, context, describe_attempts(attempts), files)
    patch, meta = llm.ask(
        Patch,
        messages,
        incident_id=context.incident.name,
        iteration=iteration,
        stage="fix",
        parts=parts,
    )
    return patch, messages, meta
