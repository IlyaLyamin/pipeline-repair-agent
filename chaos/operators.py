"""Два способа сломать пайплайн: изменить данные или код. Оригиналы не трогаются."""

from pathlib import Path

import duckdb

from agent.schemas import CodeEdit


def change_data(source: Path, target: Path, sql: str) -> None:
    """Сохранить в target копию CSV, изменённую запросом. Исходная таблица в запросе зовётся t."""
    target.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    con.execute(
        f"CREATE TABLE t AS SELECT * FROM read_csv('{source.as_posix()}', "
        "header = true, all_varchar = true)"
    )
    con.execute(f"COPY ({sql}) TO '{target.as_posix()}' (HEADER true)")
    con.close()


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
