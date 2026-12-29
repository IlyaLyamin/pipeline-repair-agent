"""Оркестратор: починка, повтор, смена гипотезы, эскалация и строка в incidents.jsonl."""

import json

from pipeline_repair.agent.fake_llm import FakeChat
from pipeline_repair.agent.llm import JsonLLM
from pipeline_repair.agent.orchestrator import MAX_ATTEMPTS, solve
from pipeline_repair.agent.schemas import VerifierReport

DIAG = {
    "category": "type_format",
    "file": "pipeline/stg_items.py",
    "line_start": 10,
    "line_end": 12,
    "root_cause": "в цене запятая вместо точки",
    "confidence": 0.7,
    "recoverable": True,
}
DIAG_UNRECOVERABLE = {
    "category": "unrecoverable",
    "file": None,
    "line_start": None,
    "line_end": None,
    "root_cause": "колонку удалили из источника",
    "confidence": 0.8,
    "recoverable": False,
}


def patch(number: int = 1) -> dict:
    return {
        "edits": [
            {
                "file": "pipeline/stg_items.py",
                "search": f"CAST(price AS{'' if number == 1 else ' ' * number}",
                "replace": f"CAST(price_brl AS{'' if number == 1 else ' ' * number}",
            }
        ],
        "rationale": f"вариант {number}",
    }


def make_llm(run_dir, answers):
    chat = FakeChat([json.dumps(answer) for answer in answers])
    return chat, JsonLLM(run_dir, "trial", chat=chat)


def pass_on_second(incident, candidate):
    return VerifierReport(visible_pass=True, stage_ms={"checks": 1.0})


def always_fail(incident, candidate):
    return VerifierReport(
        visible_pass=False,
        failed_stage="tests",
        error_excerpt="тест упал: цена не число",
        stage_ms={"tests": 2.0},
    )


def test_fixed_on_first_attempt(incident, run_dir):
    _, llm = make_llm(run_dir, [DIAG, patch(1)])
    record = solve(incident, run_dir, "fake", llm=llm, verify_fn=pass_on_second)
    assert record["outcome"] == "fixed"
    assert record["iterations"] == 1
    assert record["category"] == "type_format"
    assert record["failed_stages"] == [None]
    assert record["stage_ms"] == [{"checks": 1.0}]
    assert record["patch"]["edits"][0]["search"] == "CAST(price AS"


def test_record_has_all_documented_fields(incident, run_dir):
    _, llm = make_llm(run_dir, [DIAG, patch(1)])
    record = solve(incident, run_dir, "fake", llm=llm, verify_fn=pass_on_second)
    assert set(record) == {
        "run_id",
        "incident_id",
        "model",
        "outcome",
        "iterations",
        "repeats",
        "e2e_ms",
        "verify_ms",
        "stage_ms",
        "category",
        "failed_stages",
        "patch",
    }
    assert record["run_id"] == "trial"


def test_line_is_appended_to_incidents_file(incident, run_dir):
    _, llm = make_llm(run_dir, [DIAG, patch(1)])
    solve(incident, run_dir, "fake", llm=llm, verify_fn=pass_on_second)
    lines = (run_dir / "incidents.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["incident_id"] == "inc_06"


def test_dialog_file_keeps_what_model_saw(incident, run_dir):
    _, llm = make_llm(run_dir, [DIAG, patch(1)])
    solve(incident, run_dir, "fake", llm=llm, verify_fn=pass_on_second)
    text = (run_dir / "dialogs" / "inc_06.md").read_text(encoding="utf-8")
    assert "## диагноз 1" in text
    assert "## попытка 1" in text
    assert "CAST(price AS" in text


def test_escalates_when_diagnosis_unrecoverable(incident, run_dir):
    _, llm = make_llm(run_dir, [DIAG_UNRECOVERABLE])
    record = solve(incident, run_dir, "fake", llm=llm, verify_fn=pass_on_second)
    assert record["outcome"] == "escalated"
    assert record["category"] == "unrecoverable"
    assert record["iterations"] == 0
    assert record["patch"] is None
    assert record["failed_stages"] == []


def test_gives_up_after_all_attempts(incident, run_dir):
    # Второй диагноз тоже нужен: после двух неудач агент меняет гипотезу.
    answers = [DIAG, patch(1), patch(2), DIAG, patch(3), patch(4), patch(5)]
    _, llm = make_llm(run_dir, answers)
    record = solve(incident, run_dir, "fake", llm=llm, verify_fn=always_fail)
    assert record["outcome"] == "gave_up"
    assert record["iterations"] == MAX_ATTEMPTS
    assert record["failed_stages"] == ["tests"] * MAX_ATTEMPTS
    assert len(record["stage_ms"]) == MAX_ATTEMPTS


def test_repeat_is_counted_and_not_verified(incident, run_dir):
    answers = [DIAG, patch(1), patch(1), DIAG, patch(2)]
    _, llm = make_llm(run_dir, answers)
    verified = []

    def counting(incident, candidate):
        verified.append(candidate.edits[0].search)
        return VerifierReport(visible_pass=False, failed_stage="tests", error_excerpt="тест упал")

    record = solve(incident, run_dir, "fake", llm=llm, verify_fn=counting)
    assert record["repeats"] == 1
    assert record["iterations"] == MAX_ATTEMPTS
    # Повтор не проверяли: verify() звали только для новых патчей.
    assert verified == [patch(1)["edits"][0]["search"], patch(2)["edits"][0]["search"]]
    assert record["failed_stages"] == ["tests"] * len(verified)


def test_second_hypothesis_after_two_failures(incident, run_dir):
    answers = [DIAG, patch(1), patch(2), DIAG, patch(3)]
    _, llm = make_llm(run_dir, answers)

    def fail_twice_then_pass(incident, candidate):
        search = candidate.edits[0].search
        return VerifierReport(visible_pass=search.endswith(" " * 3), stage_ms={"run": 1.0})

    record = solve(incident, run_dir, "fake", llm=llm, verify_fn=fail_twice_then_pass)
    assert record["outcome"] == "fixed"
    assert record["iterations"] == 3
    stages = [
        json.loads(line)["stage"]
        for line in (run_dir / "llm_calls.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert stages == ["diagnose", "fix", "fix", "diagnose", "fix"]


def test_no_second_hypothesis_when_fixed_early(incident, run_dir):
    _, llm = make_llm(run_dir, [DIAG, patch(1), patch(2)])
    solve(incident, run_dir, "fake", llm=llm, verify_fn=pass_on_second)
    rows = [json.loads(line) for line in (run_dir / "llm_calls.jsonl").read_text().splitlines()]
    assert [row["stage"] for row in rows] == ["diagnose", "fix"]
    assert rows[1]["iteration"] == 1


def test_diagnose_rows_have_no_fix_iteration_gap(incident, run_dir):
    answers = [DIAG, patch(1), patch(2), DIAG, patch(3)]
    _, llm = make_llm(run_dir, answers)

    def fail_twice_then_pass(incident, candidate):
        return VerifierReport(visible_pass=candidate.edits[0].search.endswith(" " * 3))

    solve(incident, run_dir, "fake", llm=llm, verify_fn=fail_twice_then_pass)
    rows = [json.loads(line) for line in (run_dir / "llm_calls.jsonl").read_text().splitlines()]
    iterations = [row["iteration"] for row in rows if row["stage"] == "fix"]
    assert iterations == [1, 2, 3]

def test_false_recoverable_is_not_escalated_for_fixable_class(incident, run_dir):
    # Слабая модель ставит recoverable=false на исправимой поломке: пробуем патч.
    unsure = dict(DIAG, recoverable=False)
    _, llm = make_llm(run_dir, [unsure, patch(1)])
    record = solve(incident, run_dir, "fake", llm=llm, verify_fn=pass_on_second)
    assert record["outcome"] == "fixed"
    assert record["iterations"] == 1


def test_fixer_sees_whole_pipeline(incident, run_dir):
    _, llm = make_llm(run_dir, [DIAG, patch(1)])
    solve(incident, run_dir, "fake", llm=llm, verify_fn=pass_on_second)
    dialog = (run_dir / "dialogs" / "inc_06.md").read_text(encoding="utf-8")
    assert "pipeline/stg_items.py" in dialog
    assert "pipeline/stg_orders.py" in dialog
