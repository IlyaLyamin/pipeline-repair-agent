"""Пересчитать выручку по дням."""

import duckdb

con = duckdb.connect("shop.duckdb")
con.execute("""
    CREATE OR REPLACE TABLE daily_revenue AS
    SELECT
        CAST(ordered_at AS DATE) AS day,
        COUNT(*) AS orders_count,
        SUM(quantity * price) AS revenue
    FROM orders
    GROUP BY day
""")
print("Дней:", con.execute("SELECT COUNT(*) FROM daily_revenue").fetchone()[0])
