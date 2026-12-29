"""Диагноз: разбор ответа модели и grounding — файл и строки должны существовать."""

import json

from pipeline_repair.agent.context import load
from pipeline_repair.agent.diagnostician import (
    check,
    diagnose,
    from_triage,
    normalize_file,
)
from pipeline_repair.agent.fake_llm import FakeChat
from pipeline_repair.agent.llm import JsonLLM
from pipeline_repair.agent.schemas import Diagnosis

DIAG = {
    "category": "type_format",
    "file": "pipeline/stg_items.py",
    "line_start": 10,
    "line_end": 12,
    "root_cause": "в цене запятая вместо точки",
    "confidence": 0.7,
    "recoverable": True,
}


def diagnosis(**changes) -> Diagnosis:
    return Diagnosis(**{**DIAG, **changes})


def make_llm(run_dir, answers):
    chat = FakeChat([json.dumps(answer) for answer in answers])
    return chat, JsonLLM(run_dir, "trial", chat=chat)


def test_normalize_file_accepts_bare_name():
    assert normalize_file("stg_items.py") == "pipeline/stg_items.py"


def test_normalize_file_strips_prefixes():
    assert normalize_file("target/pipeline/stg_items.py") == "pipeline/stg_items.py"
    assert normalize_file("broken\\pipeline\\stg_items.py") == "pipeline/stg_items.py"


def test_normalize_file_keeps_none():
    assert normalize_file(None) is None


def test_check_accepts_existing_file_and_lines(incident):
    assert check(diagnosis(), load(incident)) == ""


def test_check_rejects_unknown_file(incident):
    problem = check(diagnosis(file="pipeline/stg_payments.py"), load(incident))
    assert "нет в пайплайне" in problem


def test_check_rejects_line_beyond_end(incident):
    problem = check(diagnosis(line_start=90, line_end=95), load(incident))
    assert "только" in problem


def test_check_rejects_protected_file(incident):
    problem = check(diagnosis(file="pipeline/load_sources.py"), load(incident))
    assert "менять нельзя" in problem


def test_check_allows_unrecoverable_without_file(incident):
    assert check(diagnosis(category="unrecoverable", recoverable=False), load(incident)) == ""


def test_from_triage_builds_diagnosis_from_log(incident):
    context = load(incident)
    fallback = from_triage(context)
    assert fallback.category == "type_format"
    assert fallback.file == "pipeline/stg_items.py"
    assert fallback.recoverable is True
    assert fallback.line_start >= 1


def test_from_triage_without_candidates_returns_none(incident):
    context = load(incident)
    context.triage.class_candidates = []
    assert from_triage(context) is None


def test_from_triage_marks_unrecoverable(incident):
    context = load(incident)
    context.triage.class_candidates = ["unrecoverable"]
    fallback = from_triage(context)
    assert fallback.category == "unrecoverable"
    assert fallback.recoverable is False


def test_diagnose_returns_grounded_answer(incident, run_dir):
    _, llm = make_llm(run_dir, [DIAG])
    answer, note, messages = diagnose(load(incident), llm)
    assert answer.category == "type_format"
    assert note == ""
    assert "Формат ответа" in messages[0]["content"]


def test_diagnose_falls_back_when_model_invents_file(incident, run_dir):
    _, llm = make_llm(run_dir, [{**DIAG, "file": "pipeline/stg_payments.py"}])
    answer, note, _ = diagnose(load(incident), llm)
    assert "нет в пайплайне" in note
    assert answer.file == "pipeline/stg_items.py"


def test_diagnose_falls_back_on_invalid_json(incident, run_dir):
    chat, llm = make_llm(run_dir, ["не json", "и это не json"])
    answer, note, _ = diagnose(load(incident), llm)
    assert "не вернула валидный JSON" in note
    assert answer.category == "type_format"
    assert len(chat.calls) == 2


def test_diagnose_writes_diagnose_stage_to_log(incident, run_dir):
    _, llm = make_llm(run_dir, [DIAG])
    diagnose(load(incident), llm)
    rows = [json.loads(line) for line in (run_dir / "llm_calls.jsonl").read_text().splitlines()]
    assert rows[0]["stage"] == "diagnose"
    assert set(rows[0]["context_tokens"]) <= {"rules", "log", "report", "schema", "code", "memory"}
    assert rows[0]["context_tokens"]["code"] > 0


def test_diagnose_mentions_avoided_category(incident, run_dir):
    _, llm = make_llm(run_dir, [DIAG])
    _, _, messages = diagnose(load(incident), llm, avoid=("nulls",))
    assert "nulls" in messages[0]["content"]
