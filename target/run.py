"""Запуск пайплайна: python target/run.py --out runs/latest

Выполняет шаги из pipeline.yaml по порядку, сохраняет каждую таблицу в parquet
и пишет stats.json. При падении шага Python печатает обычный traceback.
"""

import argparse
import importlib
import json
import sys
from pathlib import Path

import duckdb
import yaml

ROOT = Path(__file__).resolve().parent


def table_stats(con: duckdb.DuckDBPyConnection, table: str) -> dict:
    """Число строк, доля NULL по колонкам и суммы числовых колонок."""
    columns = con.execute(f"DESCRIBE {table}").fetchall()
    row_count = con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    null_share = {}
    sums = {}
    for name, dtype, *_ in columns:
        filled = con.execute(f'SELECT COUNT("{name}") FROM {table}').fetchone()[0]
        null_share[name] = round(1 - filled / row_count, 6) if row_count else 0.0
        if dtype.startswith(("DECIMAL", "INTEGER", "BIGINT", "HUGEINT", "DOUBLE", "FLOAT")):
            total = con.execute(f'SELECT SUM("{name}") FROM {table}').fetchone()[0]
            sums[name] = round(float(total or 0), 2)
    return {
        "row_count": row_count,
        "columns": {name: dtype for name, dtype, *_ in columns},
        "null_share": null_share,
        "sum": sums,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=Path("runs/latest"))
    out = parser.parse_args().out
    out.mkdir(parents=True, exist_ok=True)

    sys.path.insert(0, str(ROOT))
    steps = yaml.safe_load((ROOT / "pipeline.yaml").read_text(encoding="utf-8"))["steps"]
    con = duckdb.connect()
    stats = {}
    for step in steps:
        name = step["name"]
        print(f"[step] {name}: start", flush=True)
        importlib.import_module(f"pipeline.{name}").run(con)
        for table in step["outputs"]:
            path = (out / f"{table}.parquet").as_posix()
            con.execute(f"COPY {table} TO '{path}' (FORMAT parquet)")
            stats[table] = table_stats(con, table)
        print(f"[step] {name}: ok", flush=True)

    (out / "stats.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
