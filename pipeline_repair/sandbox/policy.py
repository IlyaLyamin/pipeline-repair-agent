"""Правила: какие файлы патчу разрешено менять.

В учебном пайплайне путь вида pipeline/<имя>.py уже требует класс Edit, поэтому run.py и тесты
закрыты там. В приложении список разрешённых файлов задаёт пользователь.
"""

from pathlib import Path

from pipeline_repair.agent.schemas import CodePatch

# Через загрузку данных агент мог бы подменить сломанный источник вместо починки.
PROTECTED = {"pipeline/load_sources.py"}


def find_violations(
    patch: CodePatch, code_dir: Path, editable: list[str] | None = None
) -> list[str]:
    """Вернуть нарушения правил. Пустой список значит, что патч можно применять.

    editable: единственные файлы, которые можно менять. None у учебного пайплайна, там закрыт
    только список PROTECTED.
    """
    found = []
    for file in dict.fromkeys(edit.file for edit in patch.edits):
        # Windows не различает регистр: Load_Sources.py там тот же самый файл.
        if editable is None and file.lower() in PROTECTED:
            found.append(f"{file}: этот файл менять нельзя")
        elif editable is not None and file not in editable:
            found.append(f"{file}: этот файл менять нельзя. Можно: {', '.join(editable)}")
        elif not (code_dir / file).is_file():
            found.append(f"{file}: такого файла нет")
    return found
