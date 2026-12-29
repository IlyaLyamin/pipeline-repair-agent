## диагноз 1

Ты ищешь причину поломки пайплайна обработки данных.

На входе: лог падения, отчёт проверки (этап, текст ошибки, отклонения) и код шагов пайплайна.
Верни JSON с полями category, file, line_start, line_end, root_cause, confidence, recoverable.

category выбирай из списка:
- schema_drift: колонку переименовали или удалили, запрос читает старое имя;
- type_format: значение приходит в другом формате, например "58,90" вместо "58.90";
- nulls: в данных появились пустые значения там, где их быть не должно;
- join_fanout: соединение размножило строки, число строк выросло;
- filter_time: условие по дате или времени отбрасывает не те строки;
- silent_logic: пайплайн не падает, но считает неверно;
- unrecoverable: поломка не в коде, починить правкой шага нельзя.

Файлы шагов написаны на SQL внутри con.execute, поэтому причина почти всегда в SQL, а не в Python.
Номер строки в traceback указывает на вызов con.execute, а не на место ошибки в запросе:
ориентируйся на текст ошибки и на запрос целиком.

file указывай путём от корня пайплайна: pipeline/stg_items.py.
line_start и line_end бери по коду файла, который тебе дан, с 1.
Если поломка не в коде или назвать файл и строки нельзя, поставь recoverable=false,
а file, line_start и line_end оставь null.
root_cause: одна фраза до 300 символов, что именно сломалось.
confidence: от 0 до 1, насколько ты уверен.

Что известно без модели:
{"step": "load_sources", "exception_type": "SilentAnomaly", "file": "pipeline/load_sources.py", "line": null, "class_candidates": ["nulls", "join_fanout", "silent_logic"]}

Лог падения:
[step] load_sources: start
[step] load_sources: ok
[step] stg_orders: start
[step] stg_orders: ok
[step] stg_items: start
[step] stg_items: ok
[step] mart_daily_category_revenue: start
[step] mart_daily_category_revenue: ok


Отчёт проверки:
{"failed_stage": "tests", "error_excerpt": "...ms WHERE order_id IS NULL')\n_______________ test_column_has_no_nulls[stg_items-product_id] ________________\ntests\\test_pipeline.py:39: in test_column_has_no_nulls\n    assert scalar(con, f\"SELECT COUNT(*) FROM {table} WHERE {column} IS NULL\") == 0\nE   AssertionError: assert 500 == 0\nE    +  where 500 = scalar(<_duckdb.DuckDBPyConnection object>, 'SELECT COUNT(*) FROM stg_items WHERE product_id IS NULL')\n__________________ test_column_has_no_nulls[stg_items-price] __________________\ntests\\test_pipeline.py:39: in test_column_has_no_nulls\n    assert scalar(con, f\"SELECT COUNT(*) FROM {table} WHERE {column} IS NULL\") == 0\nE   AssertionError: assert 500 == 0\nE    +  where 500 = scalar(<_duckdb.DuckDBPyConnection object>, 'SELECT COUNT(*) FROM stg_items WHERE price IS NULL')\n=========================== short test summary info ===========================\nFAILED tests/test_pipeline.py::test_key_is_unique[stg_items-(order_id, order_item_id)]\nFAILED tests/test_pipeline.py::test_column_has_no_nulls[stg_items-order_id]\nFAILED tests/test_pipeline.py::test_column_has_no_nulls[stg_items-product_id]\nFAILED tests/test_pipeline.py::test_column_has_no_nulls[stg_items-price] - As...\n4 failed, 10 passed", "anomalies": [{"table": "raw_items", "column": "order_id", "metric": "null_share", "baseline": 0.0, "current": 0.004419}, {"table": "raw_items", "column": "product_id", "metric": "null_share", "baseline": 0.0, "current": 0.004419}, {"table": "raw_items", "column": "price", "metric": "null_share", "baseline": 0.0, "current": 0.004419}, {"table": "raw_items", "column": "freight_value", "metric": "null_share", "baseline": 0.0, "current": 0.004419}, {"table": "stg_items", "column": "order_id", "metric": "null_share", "baseline": 0.0, "current": 0.004419}, {"table": "stg_items", "column": "product_id", "metric": "null_share", "baseline": 0.0, "current": 0.004419}, {"table": "stg_items", "column": "price", "metric": "null_share", "baseline": 0.0, "current": 0.004419}, {"table": "stg_items", "column": "freight_value", "metric": "null_share", "baseline": 0.0, "current": 0.004419}]}

Порядок шагов:
1. load_sources <- здесь поломка
2. stg_orders
3. stg_items
4. mart_daily_category_revenue

Код пайплайна:
=== pipeline/load_sources.py ===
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


Формат ответа:
{"category": "schema_drift|type_format|nulls|join_fanout|filter_time|silent_logic|unrecoverable", "file": "pipeline/stg_items.py", "line_start": 1, "line_end": 1, "root_cause": "что сломалось", "confidence": 0.0, "recoverable": true}

Починка невозможна правкой шага: эскалация.