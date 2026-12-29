# inc_14, qwen4:35b-a3b

# Попытка 1

## Инструкция

````text
You repair a broken data pipeline: Python steps that run DuckDB SQL.
Find the root cause and fix the code. The source CSV files cannot be changed.

Answer with JSON:
- reason: one short sentence, the root cause.
- category: schema_drift, type_format, nulls, join_fanout, filter_time, silent_logic or unrecoverable.
- can_fix: false only if the needed data is lost and no code change can bring it back.
- edits: replacements in the code. Empty list if can_fix is false.

Rules for edits:
- file: a path from the prompt, for example pipeline/stg_items.py.
- search: a fragment copied exactly from that file. It must occur in the file exactly once,
  so copy a whole expression or line, not a single word.
- replace: the new text for this fragment. It must differ from search.
- Keep output column names and types the same: later steps depend on them.
- Never invent values for lost data. Set can_fix to false instead.
````

## Описание поломки

````text
# What is wrong
Failed stage: tests
...F..FF......                                                           [100%]
================================== FAILURES ===================================
___________________ test_key_is_unique[stg_orders-order_id] ___________________
tests\test_pipeline.py:24: in test_key_is_unique
    assert scalar(con, f"SELECT COUNT(*) - COUNT(DISTINCT {key}) FROM {table}") == 0
E   AssertionError: assert 12000 == 0
E    +  where 12000 = scalar(<_duckdb.DuckDBPyConnection object>, 'SELECT COUNT(*) - COUNT(DISTINCT order_id) FROM stg_orders')
________________ test_column_has_no_nulls[stg_orders-order_id] ________________
tests\test_pipeline.py:39: in test_column_has_no_nulls
    assert scalar(con, f"SELECT COUNT(*) FROM {table} WHERE {column} IS NULL") == 0
E   AssertionError: assert 12000 == 0
E    +  where 12000 = scalar(<_duckdb.DuckDBPyConnection object>, 'SELECT COUNT(*) FROM stg_orders WHERE order_id IS NULL')
_______________ test_column_has_no_nulls[stg_orders-order_date] _______________
tests\test_pipeline.py:39: in test_column_has_no_nulls
    assert scalar(con, f"SELECT COUNT(*) FROM {table} WHERE {column} IS NULL") == 0
E   AssertionError: assert 12000 == 0
E    +  where 12000 = scalar(<_duckdb.DuckDBPyConnection object>, 'SELECT COUNT(*) FROM stg_orders WHERE order_date IS NULL')
=========================== short test summary info ===========================
FAILED tests/test_pipeline.py::test_key_is_unique[stg_orders-order_id] - Asse...
FAILED tests/test_pipeline.py::test_column_has_no_nulls[stg_orders-order_id]
FAILED tests/test_pipeline.py::test_column_has_no_nulls[stg_orders-order_date]
3 failed, 11 passed
raw_orders row_count: normally about 99000.0, now 111441.0
raw_orders.order_id null_share: normally about 0.0, now 0.10768
raw_orders.customer_id null_share: normally about 0.0, now 0.10768
raw_orders.order_purchase_timestamp null_share: normally about 0.0, now 0.10768
raw_orders.order_approved_at null_share: normally about 0.0016, now 0.109116
raw_orders.order_delivered_carrier_date null_share: normally about 0.018, now 0.12368
raw_orders.order_delivered_customer_date null_share: normally about 0.03, now 0.134286
raw_orders.order_estimated_delivery_date null_share: normally about 0.0, now 0.10768
stg_orders row_count: normally about 96000.0, now 108478.0
stg_orders.order_id null_share: normally about 0.0, now 0.110622
stg_orders.order_purchase_timestamp null_share: normally about 0.0, now 0.110622
stg_orders.order_date null_share: normally about 0.0, now 0.110622
# Source columns compared with the last healthy run
no changes
# Code
## pipeline/mart_daily_category_revenue.py
```python
"""Шаг 4: витрина. Выручка (без доставки) за каждый день в каждой категории."""

import duckdb


def run(con: duckdb.DuckDBPyConnection) -> None:
    # LEFT JOIN: товар без категории или перевода не должен пропасть из выручки.
    con.execute("""
        CREATE OR REPLACE TABLE mart_daily_category_revenue AS
        SELECT
            o.order_date,
            COALESCE(
                c.product_category_name_english,
                p.product_category_name,
                'unknown'
            ) AS category,
            COUNT(*) AS items_count,
            SUM(i.price) AS revenue
        FROM stg_items AS i
        JOIN stg_orders AS o ON i.order_id = o.order_id
        LEFT JOIN raw_products AS p ON i.product_id = p.product_id
        LEFT JOIN raw_categories AS c ON p.product_category_name = c.product_category_name
        GROUP BY 1, 2
    """)
```
## pipeline/stg_items.py
```python
"""Шаг 3: очищенные позиции. Одна строка = один товар в заказе."""

import duckdb


def run(con: duckdb.DuckDBPyConnection) -> None:
    # DECIMAL, а не float: деньги складываются точно, и хеши не меняются от запуска к запуску.
    con.execute("""
        CREATE OR REPLACE TABLE stg_items AS
        SELECT
            order_id,
            CAST(order_item_id AS INTEGER) AS order_item_id,
            product_id,
            CAST(price AS DECIMAL(10, 2)) AS price,
            CAST(freight_value AS DECIMAL(10, 2)) AS freight_value
        FROM raw_items
    """)
```
## pipeline/stg_orders.py
```python
"""Шаг 2: очищенные заказы. Одна строка = один доставленный заказ."""

import duckdb


def run(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("""
        CREATE OR REPLACE TABLE stg_orders AS
        SELECT
            order_id,
            order_status,
            CAST(order_purchase_timestamp AS TIMESTAMP) AS order_purchase_timestamp,
            CAST(order_purchase_timestamp AS DATE) AS order_date
        FROM raw_orders
        WHERE order_status = 'delivered'
    """)
```
````

## Модель ответила

````text
{
  "reason": "The raw_orders CSV contains malformed rows (likely embedded delimiters in fields) that DuckDB misparses, shifting columns and producing NULLs in order_id and order_date; the stg_orders step lacks a filter to remove these corrupt rows.",
  "category": "type_format",
  "can_fix": true,
  "edits": [
    {
      "file": "pipeline/stg_orders.py",
      "search": "        WHERE order_status = 'delivered'",
      "replace": "        WHERE order_status = 'delivered'\n          AND order_id IS NOT NULL\n          AND order_purchase_timestamp IS NOT NULL"
    }
  ]
}
````

## Итог

````text
fixed, попыток: 1, повторов: 0
````
