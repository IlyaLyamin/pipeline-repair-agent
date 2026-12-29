"""Шаг 2: очищенные заказы. Одна строка = один доставленный заказ."""

import duckdb

con = duckdb.connect("olist.duckdb")
con.execute("""
    CREATE OR REPLACE TABLE stg_orders AS
    SELECT
        order_id,
        customer_id,
        CAST(order_purchase_timestamp AS TIMESTAMP) AS purchased_at,
        CAST(order_purchase_timestamp AS DATE) AS order_date
    FROM raw_orders
    WHERE order_status = 'delivered'
""")
print("stg_orders", con.execute("SELECT COUNT(*) FROM stg_orders").fetchone()[0])
