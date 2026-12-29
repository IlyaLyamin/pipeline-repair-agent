"""Общая заготовка инцидента для тестов агента: файлы, лог и отчёт как у настоящей поломки."""

import json

import pytest

PIPELINE = '''"""Шаг 3: очищенные позиции."""

import duckdb


def run(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("""
        CREATE OR REPLACE TABLE stg_items AS
        SELECT
            order_id,
            CAST(price AS DECIMAL(10, 2)) AS price
        FROM raw_items
    """)
'''

ORDERS = '''"""Шаг 2: заказы."""

import duckdb


def run(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("CREATE OR REPLACE TABLE stg_orders AS SELECT order_id FROM raw_orders")
'''

REPORT = {
    "visible_pass": False,
    "failed_stage": "run",
    "error_excerpt": "_duckdb.ConversionException: Could not convert string '58,90' to DECIMAL",
    "anomalies": [],
    "policy_violations": [],
}


@pytest.fixture
def incident(tmp_path):
    """Папка поломки с двумя шагами, логом и report.json."""
    folder = tmp_path / "chaos" / "incidents" / "inc_06"
    pipeline = folder / "broken" / "pipeline"
    pipeline.mkdir(parents=True)
    (pipeline / "stg_items.py").write_text(PIPELINE, encoding="utf-8")
    (pipeline / "stg_orders.py").write_text(ORDERS, encoding="utf-8")
    (pipeline / "load_sources.py").write_text("SOURCES = {}\n", encoding="utf-8")
    (folder / "run.log").write_text(
        'Traceback (most recent call last):\n  File "pipeline/stg_items.py", line 8, in run\n'
        "_duckdb.ConversionException: Could not convert string '58,90' to DECIMAL\n",
        encoding="utf-8",
    )
    (folder / "report.json").write_text(json.dumps(REPORT), encoding="utf-8")
    return folder


@pytest.fixture
def run_dir(tmp_path):
    folder = tmp_path / "runs" / "trial"
    folder.mkdir(parents=True)
    return folder
