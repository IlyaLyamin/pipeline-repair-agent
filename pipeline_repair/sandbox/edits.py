"""Применение правок к копии пайплайна."""

from pathlib import Path

from pipeline_repair.agent.schemas import CodeEdit


def change_code(code_dir: Path, edits: list[CodeEdit]) -> None:
    """Заменить фрагменты в копии пайплайна. Каждый фрагмент должен встречаться ровно один раз."""
    for edit in edits:
        path = code_dir / edit.file
        text = path.read_text(encoding="utf-8")
        count = text.count(edit.search)
        if count != 1:
            raise ValueError(f"{edit.file}: фрагмент {edit.search!r} найден {count} раз, а нужен 1")
        # Переводы строк оставляем как были, иначе git покажет изменённым весь файл.
        newline = "\r\n" if b"\r\n" in path.read_bytes() else "\n"
        path.write_text(text.replace(edit.search, edit.replace), encoding="utf-8", newline=newline)
