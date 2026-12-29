"""Порт под приложение: файлы из настроек, патч-схема без путей, события наружу."""

import json

from pipeline_repair.agent.context import (
    PROJECT_RULES,
    describe_changes,
    load,
    read_prompt,
)
from pipeline_repair.agent.diagnostician import diagnose
from pipeline_repair.agent.fake_llm import FakeChat
from pipeline_repair.agent.fixer import propose
from pipeline_repair.agent.llm import JsonLLM
from pipeline_repair.agent.orchestrator import solve
from pipeline_repair.agent.schemas import Diagnosis, VerifierReport
from pipeline_repair.agent.triage import triage_from_incident

LOAD = '"""Загрузка заказов."""\n\ndef run(con):\n    con.execute("CREATE TABLE orders AS SELECT 1 AS id")\n'
MART = '"""Витрина."""\n\ndef run(con):\n    con.execute("CREATE OR REPLACE TABLE orders_mart AS SELECT * FROM orders")\n'
PROJECT = {
    "settings": {
        "name": "Мой пайплайн",
        "folder": "shop",
        "tasks": [{"file": "load_orders.py"}, {"file": "build_mart.py"}],
        "editable": ["load_orders.py", "build_mart.py"],
    },
    "files": ["load_orders.py", "build_mart.py"],
    "norm": {"headers": {"orders.csv": ["id", "amount"]}},
}
REPORT = {"visible_pass": False, "failed_stage": "checks", "anomalies": [{"metric": "sum", "table": "orders_mart"}]}
DIAGNOSIS = {
    "category": "schema_drift",
    "file": "build_mart.py",
    "line_start": 1,
    "line_end": 1,
    "root_cause": "витрина читает не ту таблицу",
    "confidence": 0.6,
    "recoverable": True,
}
ANSWER = {
    "edits": [{"file": "build_mart.py", "search": "FROM orders", "replace": "FROM orders_raw"}],
    "rationale": "поправил источник витрины",
}


def make_project(tmp_path, report=None):
    incident = tmp_path / "inc_app"
    (incident / "broken").mkdir(parents=True)
    (incident / "broken" / "load_orders.py").write_text(LOAD, encoding="utf-8")
    (incident / "broken" / "build_mart.py").write_text(MART, encoding="utf-8")
    (incident / "project.json").write_text(json.dumps(PROJECT, ensure_ascii=False), encoding="utf-8")
    if report:
        (incident / "report.json").write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
    (incident / "run.log").write_text("", encoding="utf-8")
    return incident


def test_project_context_takes_files_and_steps_from_settings(tmp_path):
    context = load(make_project(tmp_path))
    assert context.project is not None
    assert set(context.code) == {"load_orders.py", "build_mart.py"}
    assert context.steps == ["load_orders", "build_mart"]


def test_propose_accepts_file_names_of_any_project(tmp_path):
    incident = make_project(tmp_path)
    chat = FakeChat([json.dumps(ANSWER)])
    llm = JsonLLM(tmp_path / "run", "trial", chat=chat)
    patch, _, meta = propose(Diagnosis(**DIAGNOSIS), load(incident), [], llm, 1)
    assert meta["valid_json"] is True and len(chat.calls) == 1
    assert patch.edits[0].file == "build_mart.py"


def test_silent_triage_finds_script_by_table(tmp_path):
    triage = triage_from_incident(make_project(tmp_path, report=REPORT))
    assert triage.file == "build_mart.py"
    assert triage.step == "build_mart"
    assert triage.exception_type == "SilentAnomaly"


def test_events_go_to_app(tmp_path):
    incident = make_project(tmp_path)
    chat = FakeChat([json.dumps(DIAGNOSIS), json.dumps(ANSWER)])
    llm = JsonLLM(tmp_path / "run", "trial", chat=chat)
    events = []
    solve(
        incident,
        tmp_path / "run",
        "test-model",
        llm=llm,
        verify_fn=lambda inc, patch: VerifierReport(visible_pass=True, stage_ms={"checks": 1.0}),
        on_event=lambda kind, **data: events.append((kind, data)),
    )
    assert [kind for kind, _ in events] == ["ask", "diagnosis", "ask", "answer", "verified"]
    by_kind = dict(events)
    # Эти поля читает app/static/run.js, без них страница запуска не нарисуется.
    assert by_kind["diagnosis"]["reason"] == DIAGNOSIS["root_cause"]
    assert by_kind["answer"]["can_fix"] is True and by_kind["answer"]["reason"]
    assert by_kind["verified"]["report"]["failed_stage"] is None
    assert by_kind["verified"]["stage_ms"] == {"checks": 1.0}


def test_diagnosis_keeps_file_name_of_project(tmp_path):
    llm = JsonLLM(tmp_path / "run", "trial", chat=FakeChat([json.dumps(DIAGNOSIS)]))
    diagnosis, note, messages = diagnose(load(make_project(tmp_path)), llm)
    assert diagnosis.file == "build_mart.py" and note == ""
    assert "pipeline/" not in messages[0]["content"]


def test_model_sees_why_policy_rejected_patch(tmp_path):
    chat = FakeChat([json.dumps(DIAGNOSIS), json.dumps(ANSWER), json.dumps(ANSWER)])
    llm = JsonLLM(tmp_path / "run", "trial", chat=chat)
    rejected = VerifierReport(
        visible_pass=False, failed_stage="policy", policy_violations=["этот файл менять нельзя"]
    )
    events = []
    solve(
        make_project(tmp_path),
        tmp_path / "run",
        "test-model",
        llm=llm,
        verify_fn=lambda inc, patch: rejected,
        on_event=lambda kind, **data: events.append((kind, data)),
    )
    assert "этот файл менять нельзя" in str(chat.calls[2])
    assert dict(events)["repeat"]["repeat_of"] == 1


def test_lost_column_is_not_called_net(tmp_path):
    incident = make_project(tmp_path)
    (incident / "broken" / "orders.csv").write_text("id\n1\n", encoding="utf-8")
    text = describe_changes(load(incident))
    assert "пропали колонки amount; новых колонок нет" in text


def test_crash_triage_finds_project_script(tmp_path):
    incident = make_project(tmp_path)
    log = 'File "build_mart.py", line 4, in <module>\n_duckdb.BinderException: Binder Error: no'
    (incident / "run.log").write_text(log, encoding="utf-8")
    triage = triage_from_incident(incident)
    assert (triage.file, triage.line) == ("build_mart.py", 4)


def test_project_rules_match_prompts():
    prompts = read_prompt("diagnose") + read_prompt("fix")
    assert all(old in prompts for old in PROJECT_RULES)
