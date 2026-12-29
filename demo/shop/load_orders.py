"""Загрузить заказы из выгрузки магазина."""

import duckdb

con = duckdb.connect("shop.duckdb")
con.execute("""
    CREATE OR REPLACE TABLE orders AS
    SELECT
        CAST(order_id AS INTEGER) AS order_id,
        CAST(product_id AS INTEGER) AS product_id,
        CAST(quantity AS INTEGER) AS quantity,
        CAST(price AS DECIMAL(10, 2)) AS price, 
        CAST(ordered_at AS TIMESTAMP) AS ordered_at
    FROM read_csv('data/orders.csv', header = true, all_varchar = true)
""")
print("Заказов:", con.execute("SELECT COUNT(*) FROM orders").fetchone()[0])
