"""Те же проверки, что в target/tests, под базу примера «Выручка Olist»."""

import os
from pathlib import Path

import duckdb
import pytest

# Приложение передаёт путь к базе в PIPELINE_DB; при проверке правки это копия.
DB = os.environ.get("PIPELINE_DB") or str(Path(__file__).resolve().parents[1] / "olist.duckdb")


@pytest.fixture(scope="module")
def con():
    connection = duckdb.connect(DB, read_only=True)
    yield connection
    connection.close()


def scalar(con, sql):
    return con.execute(sql).fetchone()[0]


@pytest.mark.parametrize("table", ["stg_orders", "stg_items", "daily_category_revenue"])
def test_table_is_not_empty(con, table):
    assert scalar(con, f"SELECT COUNT(*) FROM {table}") > 0


@pytest.mark.parametrize(
    ("table", "key"),
    [
        ("stg_orders", "order_id"),
        ("stg_items", "(order_id, order_item_id)"),
        ("daily_category_revenue", "(order_date, category)"),
    ],
)
def test_key_is_unique(con, table, key):
    assert scalar(con, f"SELECT COUNT(*) - COUNT(DISTINCT {key}) FROM {table}") == 0


@pytest.mark.parametrize(
    ("table", "column"),
    [
        ("stg_orders", "order_id"),
        ("stg_orders", "order_date"),
        ("stg_items", "order_id"),
        ("stg_items", "product_id"),
        ("stg_items", "price"),
        ("daily_category_revenue", "category"),
    ],
)
def test_column_has_no_nulls(con, table, column):
    assert scalar(con, f"SELECT COUNT(*) FROM {table} WHERE {column} IS NULL") == 0


def test_prices_are_positive(con):
    assert scalar(con, "SELECT COUNT(*) FROM stg_items WHERE price <= 0") == 0


def test_revenue_is_positive(con):
    assert scalar(con, "SELECT COUNT(*) FROM daily_category_revenue WHERE revenue <= 0") == 0
