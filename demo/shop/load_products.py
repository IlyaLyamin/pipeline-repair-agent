"""Загрузить список товаров."""

import duckdb

con = duckdb.connect("shop.duckdb")
con.execute("""
    CREATE OR REPLACE TABLE products AS
    SELECT
        CAST(product_id AS INTEGER) AS product_id,
        title,
        category,
        CAST(stock AS INTEGER) AS stock
    FROM read_csv('data/products.csv', header = true, all_varchar = true)
""")
print("Товаров:", con.execute("SELECT COUNT(*) FROM products").fetchone()[0])
