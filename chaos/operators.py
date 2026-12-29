"""Сломать данные пайплайна. Код меняет change_code из pipeline_repair/sandbox/edits.py."""

from pathlib import Path

import duckdb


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
