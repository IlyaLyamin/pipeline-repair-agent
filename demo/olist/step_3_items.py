"""Шаг 3: очищенные позиции. Одна строка = один товар в заказе."""

import duckdb

con = duckdb.connect("olist.duckdb")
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
print("stg_items", con.execute("SELECT COUNT(*) FROM stg_items").fetchone()[0])
