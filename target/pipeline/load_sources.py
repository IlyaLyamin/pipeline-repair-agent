"""Шаг 1: загрузить исходные CSV в DuckDB без изменений."""

import os
from pathlib import Path

import duckdb

RAW = Path(os.environ.get("PIPELINE_RAW_DIR", "data/raw"))

SOURCES = {
    "raw_orders": "olist_orders_dataset.csv",
    "raw_items": "olist_order_items_dataset.csv",
    "raw_products": "olist_products_dataset.csv",
    "raw_categories": "product_category_name_translation.csv",
}


def run(con: duckdb.DuckDBPyConnection) -> None:
    for table, filename in SOURCES.items():
        path = (RAW / filename).as_posix()
        # Все колонки читаем как текст: типы явно задают следующие шаги.
        con.execute(f"""
            CREATE OR REPLACE TABLE {table} AS
            SELECT * FROM read_csv('{path}', header = true, all_varchar = true)
        """)
