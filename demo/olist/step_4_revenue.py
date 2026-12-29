"""Шаг 4: витрина. Выручка (без доставки) за каждый день в каждой категории."""

import duckdb

con = duckdb.connect("olist.duckdb")
# LEFT JOIN: товар без категории или перевода не должен пропасть из выручки.
con.execute("""
    CREATE OR REPLACE TABLE daily_category_revenue AS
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
print("daily_category_revenue", con.execute(
    "SELECT COUNT(*) FROM daily_category_revenue").fetchone()[0])
