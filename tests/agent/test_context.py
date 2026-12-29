"""Сборка контекста: что именно попадает в промпт и что туда не попадает."""

import json

from pipeline_repair.agent.context import (
    code_text,
    describe_report,
    describe_triage,
    diagnose_messages,
    fix_messages,
    focus_files,
    load,
    tail,
)
from pipeline_repair.agent.llm import PARTS
from pipeline_repair.agent.schemas import Diagnosis


def test_load_collects_code_log_and_report(incident):
    context = load(incident)
    assert set(context.code) == {
        "pipeline/stg_items.py",
        "pipeline/stg_orders.py",
        "pipeline/load_sources.py",
    }
    assert "ConversionException" in context.log
    assert context.report["failed_stage"] == "run"
    assert context.triage.file == "pipeline/stg_items.py"


def test_load_reads_step_order_from_pipeline_yaml(incident):
    context = load(incident)
    assert context.steps[:2] == ["load_sources", "stg_orders"]
    assert "mart_daily_category_revenue" in context.steps


def test_focus_files_prefers_diagnosis_then_triage(incident):
    context = load(incident)
    diagnosis = Diagnosis(
        category="type_format",
        file="pipeline/stg_orders.py",
        line_start=1,
        line_end=2,
        root_cause="x",
        confidence=0.5,
        recoverable=True,
    )
    # Файл из диагноза идёт первым, файл из триажа остаётся рядом как контекст.
    assert focus_files(context, diagnosis) == ["pipeline/stg_orders.py", "pipeline/stg_items.py"]
    assert focus_files(context) == ["pipeline/stg_items.py"]


def test_focus_files_without_triage_file_skips_load_sources(incident):
    context = load(incident)
    context.triage.file = None
    assert focus_files(context) == ["pipeline/stg_items.py", "pipeline/stg_orders.py"]


def test_code_text_marks_broken_step(incident):
    context = load(incident)
    text = code_text(context, ["pipeline/stg_items.py"])
    assert "=== pipeline/stg_items.py ===" in text
    assert "CAST(price AS DECIMAL(10, 2))" in text
    assert text.count("=== ") == 1


def test_diagnose_parts_cover_documented_keys(incident):
    _, parts = diagnose_messages(load(incident))
    assert set(parts) <= set(PARTS)
    assert {"rules", "log", "report", "code", "schema"} <= set(parts)
    assert "pipeline/stg_items.py" in parts["code"]


def test_fix_parts_include_diagnosis_and_memory(incident):
    context = load(incident)
    diagnosis = Diagnosis(
        category="type_format",
        file="pipeline/stg_items.py",
        line_start=1,
        line_end=10,
        root_cause="запятая в цене",
        confidence=0.7,
        recoverable=True,
    )
    messages, parts = fix_messages(diagnosis, context, "Прошлые попытки по этой же поломке.", ["pipeline/stg_items.py"])
    assert "запятая в цене" in messages[0]["content"]
    assert "Прошлые попытки" in parts["memory"]
    assert parts["schema"].startswith("Формат ответа")


def test_describe_report_drops_service_fields(incident):
    text = describe_report(
        {"failed_stage": "tests", "error_excerpt": "упал тест", "anomalies": [], "policy_violations": ["x"]}
    )
    assert json.loads(text) == {"failed_stage": "tests", "error_excerpt": "упал тест", "anomalies": []}


def test_describe_report_truncates_long_excerpt():
    text = describe_report({"failed_stage": "run", "error_excerpt": "а" * 5000})
    assert len(json.loads(text)["error_excerpt"]) <= 1300


def test_describe_triage_has_no_csv_values(incident):
    text = describe_triage(load(incident))
    assert "58,90" not in text
    assert "class_candidates" in text


def test_tail_keeps_end_of_log():
    assert tail("abcdef", 3) == "...def"
    assert tail("abc", 10) == "abc"
