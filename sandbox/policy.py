"""Правила: какие файлы патчу разрешено менять.

Путь вида pipeline/<имя>.py уже требует класс Edit, поэтому run.py и тесты закрыты там.
"""

from pathlib import Path

from agent.schemas import Patch

# Через загрузку данных агент мог бы подменить сломанный источник вместо починки.
PROTECTED = {"pipeline/load_sources.py"}


def find_violations(patch: Patch, code_dir: Path) -> list[str]:
    """Вернуть нарушения правил. Пустой список значит, что патч можно применять."""
    found = []
    for file in dict.fromkeys(edit.file for edit in patch.edits):
        # Windows не различает регистр: Load_Sources.py там тот же самый файл.
        if file.lower() in PROTECTED:
            found.append(f"{file}: этот файл менять нельзя")
        elif not (code_dir / file).is_file():
            found.append(f"{file}: такого файла нет")
    return found
