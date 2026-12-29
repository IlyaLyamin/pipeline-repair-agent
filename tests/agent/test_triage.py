"""Triage разбирает лог и отчёт: 8 dev-поломок проверяются на фикстурах."""

import json

import pytest

from pipeline_repair.agent.triage import triage_from_incident, triage_from_text

# Падение в DuckDB: имя класса с точкой, путь относительный, номер строки из traceback.
CRASH_LOG = """Traceback (most recent call last):
  File "target/run.py", line 42, in main
    step_run(con, name)
  File "pipeline/stg_items.py", line 11, in run
    con.execute(\"\"\"
_duckdb.BinderException: Binder Error: Referenced column "price_brl" not found in FROM clause!
"""

# Тихая поломка: пайплайна нет падения, есть отчёт верификатора с аномалией.
SILENT_REPORT = {
    "visible_pass": False,
    "failed_stage": "checks",
    "error_excerpt": "статистика далека от нормы",
    "anomalies": [
        {"table": "stg_items", "column": "price", "metric": "sum",
         "baseline": 13000000.0, "current": 1200000.0}
    ],
    "policy_violations": [],
}

MISSING_SOURCE_LOG = """Traceback (most recent call last):
  File "pipeline/load_sources.py", line 20, in run
    con.execute(f"CREATE TABLE raw_orders AS SELECT * FROM read_csv('{path}')")
_duckdb.IOException: IO Error: No files found that match the pattern "data/raw/olist_orders_dataset.csv"
"""


def test_crash_gives_file_step_and_line():
    triage = triage_from_text(CRASH_LOG)
    assert triage.exception_type == "BinderException"
    assert triage.file == "pipeline/stg_items.py"
    assert triage.step == "stg_items"
    assert triage.line == 11
    assert triage.class_candidates[0] == "schema_drift"


def test_crash_candidates_are_from_catalog():
    triage = triage_from_text(CRASH_LOG)
    assert set(triage.class_candidates) <= {
        "schema_drift", "type_format", "nulls", "join_fanout",
        "filter_time", "silent_logic", "unrecoverable",
    }


def test_silent_fault_has_no_traceback():
    triage = triage_from_text("", SILENT_REPORT)
    assert triage.exception_type == "SilentAnomaly"
    assert triage.line is None
    assert triage.file == "pipeline/stg_items.py"
    assert triage.step == "stg_items"
    assert "filter_time" in triage.class_candidates


def test_missing_source_is_unrecoverable_candidate():
    triage = triage_from_text(MISSING_SOURCE_LOG)
    assert triage.step == "load_sources"
    assert triage.class_candidates[0] == "unrecoverable"


def test_triage_reads_incident_folder(tmp_path):
    (tmp_path / "run.log").write_text(CRASH_LOG, encoding="utf-8")
    (tmp_path / "report.json").write_text(json.dumps(SILENT_REPORT), encoding="utf-8")
    triage = triage_from_incident(tmp_path)
    assert triage.file == "pipeline/stg_items.py"


def test_empty_incident_does_not_crash(tmp_path):
    triage = triage_from_incident(tmp_path)
    assert triage.exception_type == "SilentAnomaly"
    assert triage.file is None and triage.step is None


@pytest.mark.parametrize("candidates_limit", [7])
def test_candidates_fit_schema_limit(candidates_limit):
    report = {"failed_stage": "checks", "anomalies": [
        {"table": "stg_items", "column": "price", "metric": "sum", "baseline": 1.0, "current": 2.0},
        {"table": "stg_items", "column": None, "metric": "row_count", "baseline": 1.0, "current": 2.0},
        {"table": "stg_items", "column": "price", "metric": "null_share", "baseline": 0.0, "current": 0.5},
    ]}
    triage = triage_from_text("", report)
    assert len(triage.class_candidates) <= candidates_limit

def test_silent_fault_in_raw_points_to_its_consumer():
    report = {
        "visible_pass": False,
        "failed_stage": "tests",
        "anomalies": [
            {"table": "raw_items", "column": "order_id", "metric": "null_share",
             "baseline": 0.0, "current": 0.004},
            {"table": "stg_items", "column": "order_id", "metric": "null_share",
             "baseline": 0.0, "current": 0.004},
        ],
    }
    triage = triage_from_text("", report)
    assert triage.step == "stg_items"
    assert triage.file == "pipeline/stg_items.py"


def test_silent_fault_only_in_raw_points_to_consumer_step():
    report = {
        "failed_stage": "tests",
        "anomalies": [
            {"table": "raw_items", "column": "price", "metric": "null_share",
             "baseline": 0.0, "current": 0.004},
        ],
    }
    triage = triage_from_text("", report)
    assert triage.step == "stg_items"
