"""Хеш таблицы, который зависит только от данных.

Не влияют: порядок строк и колонок, DECIMAL или DOUBLE, DATE или TIMESTAMP в полночь.
"""

import hashlib
from pathlib import Path

import duckdb
import pandas as pd


def _normalize(column: pd.Series) -> pd.Series:
    if pd.api.types.is_datetime64_any_dtype(column):
        text = column.dt.strftime("%Y-%m-%d %H:%M:%S")
    elif pd.api.types.is_numeric_dtype(column):
        text = column.map("{:.2f}".format, na_action="ignore")
    else:
        text = column
    return text.astype(object).where(column.notna(), "<NULL>").astype(str)


def table_hash(df: pd.DataFrame) -> str:
    df = df.reindex(sorted(df.columns), axis=1).apply(_normalize)
    df = df.sort_values(list(df.columns)).reset_index(drop=True)
    csv = df.to_csv(index=False, lineterminator="\n")
    return hashlib.sha256(csv.encode("utf-8")).hexdigest()


def hash_run(out: Path) -> dict[str, str]:
    """Хеши всех parquet-таблиц из папки одного запуска."""
    return {
        path.stem: table_hash(duckdb.read_parquet(path.as_posix()).df())
        for path in sorted(Path(out).glob("*.parquet"))
    }
