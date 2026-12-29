"""Пересчитать остатки на складе: было минус продано."""

import duckdb

con = duckdb.connect("shop.duckdb")
con.execute("""
    CREATE OR REPLACE TABLE stock_left AS
    SELECT
        p.product_id,
        p.title,
        p.stock - COALESCE(SUM(o.quantity), 0) AS left_count
    FROM products AS p
    LEFT JOIN orders AS o ON p.product_id = o.product_id
    GROUP BY p.product_id, p.title, p.stock
""")
print("Товаров на складе:", con.execute("SELECT COUNT(*) FROM stock_left").fetchone()[0])
