"""Статистика любой базы DuckDB: строки, типы, доля пустых и суммы по колонкам."""

from pathlib import Path

import duckdb

NUMBERS = (
    "DECIMAL",
    "TINYINT",
    "SMALLINT",
    "INTEGER",
    "BIGINT",
    "HUGEINT",
    "UTINYINT",
    "USMALLINT",
    "UINTEGER",
    "UBIGINT",
    "UHUGEINT",
    "DOUBLE",
    "FLOAT",
)


class DatabaseError(Exception):
    """Базу не удалось прочитать. Текст показываем пользователю."""


def quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def read_stats(path: Path) -> dict:
    """Статистика всех таблиц в том же виде, что baseline/stats.json. Базу только читаем."""
    if not path.is_file():
        raise DatabaseError(f"Файла базы нет: {path}")
    with open(path, "rb") as file:
        if file.read(15) == b"SQLite format 3":
            raise DatabaseError("Это база SQLite, а приложение пока работает только с DuckDB.")
    try:
        with duckdb.connect(str(path), read_only=True) as con:
            tables = con.execute(
                "SELECT schema_name, table_name FROM duckdb_tables() "
                "WHERE NOT internal AND NOT temporary ORDER BY ALL"
            ).fetchall()
            return {
                table if schema == "main" else f"{schema}.{table}": table_stats(con, schema, table)
                for schema, table in tables
            }
    except duckdb.Error as error:
        raise DatabaseError(f"Не получилось прочитать базу: {error}") from error


def table_stats(con: duckdb.DuckDBPyConnection, schema: str, table: str) -> dict:
    source = f"{quote(schema)}.{quote(table)}"
    columns = {name: dtype for name, dtype, *_ in con.execute(f"DESCRIBE {source}").fetchall()}
    # Все числа одним проходом по таблице. NaN в дробных колонках считаем пустым значением.
    parts, numeric = ["COUNT(*)"], []
    for name, dtype in columns.items():
        column = quote(name)
        good = f"{column} IS NOT NULL"
        if dtype in ("DOUBLE", "FLOAT"):
            good += f" AND NOT isnan({column})"
        parts.append(f"COUNT(*) FILTER ({good})")
        if dtype.startswith(NUMBERS) and not dtype.endswith("]"):
            numeric.append(name)
            parts.append(f"CAST(SUM({column}) FILTER ({good}) AS DOUBLE)")
    values = iter(con.execute(f"SELECT {', '.join(parts)} FROM {source}").fetchone())
    rows = next(values)
    null_share, sums = {}, {}
    for name in columns:
        filled = next(values)
        null_share[name] = round(1 - filled / rows, 6) if rows else 0.0
        if name in numeric:
            sums[name] = round(next(values) or 0, 2)
    return {"row_count": rows, "columns": columns, "null_share": null_share, "sum": sums}
