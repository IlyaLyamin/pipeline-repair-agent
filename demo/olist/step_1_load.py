"""Шаг 1: загрузить исходные CSV в DuckDB без изменений."""

import duckdb

SOURCES = {
    "raw_orders": "olist_orders_dataset.csv",
    "raw_items": "olist_order_items_dataset.csv",
    "raw_products": "olist_products_dataset.csv",
    "raw_categories": "product_category_name_translation.csv",
}

con = duckdb.connect("olist.duckdb")
for table, filename in SOURCES.items():
    # Все колонки читаем как текст: типы явно задают следующие шаги.
    con.execute(f"""
        CREATE OR REPLACE TABLE {table} AS
        SELECT * FROM read_csv('data/{filename}', header = true, all_varchar = true)
    """)
    print(table, con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
