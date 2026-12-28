"""Простой агент: повторы, память, лимит попыток, запись incidents.jsonl."""

import json

from agent.fake_llm import FakeChat
from agent.llm import JsonLLM
from agent.schemas import VerifierReport
from agent.simple import MAX_ATTEMPTS, Attempt, describe_attempts, find_repeat, solve

PATCH_1 = json.dumps({"edits": [{"file": "pipeline/stg_items.py",
                                 "search": "CAST(price AS", "replace": "CAST(price_brl AS"}],
                      "rationale": "колонку переименовали"})
PATCH_2 = json.dumps({"edits": [{"file": "pipeline/stg_items.py",
                                 "search": "CAST(price_brl AS", "replace": "CAST(REPLACE(price_brl, ',', '.') AS"}],
                      "rationale": "другой вариант"})


def make_incident(tmp_path):
    incident = tmp_path / "chaos" / "incidents" / "inc_01"
    (incident / "broken" / "pipeline").mkdir(parents=True)
    (incident / "broken" / "pipeline" / "stg_items.py").write_text(
        "def run(con):\n    con.execute('''SELECT CAST(price AS DECIMAL) AS price''')\n",
        encoding="utf-8",
    )
    (incident / "run.log").write_text("_duckdb.BinderException: колонка не найдена\n", encoding="utf-8")
    (incident / "report.json").write_text(json.dumps({
        "visible_pass": False, "failed_stage": "run", "error_excerpt": "Binder Error",
        "anomalies": [], "policy_violations": [],
    }), encoding="utf-8")
    return incident


def make_llm(tmp_path, answers):
    chat = FakeChat(answers)
    run_dir = tmp_path / "runs" / "trial"
    run_dir.mkdir(parents=True)
    return chat, JsonLLM(run_dir, "trial", chat=chat)


def failing_verify_then_ok(calls):
    def verify(incident, patch):
        calls.append(patch)
        if len(calls) == 1:
            return VerifierReport(visible_pass=False, failed_stage="run",
                                  error_excerpt="Binder Error: price_brl", stage_ms={"run": 5.0})
        return VerifierReport(visible_pass=True, stage_ms={"run": 4.0})
    return verify


def test_solve_repairs_on_second_attempt(tmp_path):
    incident = make_incident(tmp_path)
    chat, llm = make_llm(tmp_path, [PATCH_1, PATCH_2])
    calls = []
    record = solve(incident, llm.run_dir, "fake", llm=llm, verify_fn=failing_verify_then_ok(calls))

    assert record["outcome"] == "fixed"
    assert record["iterations"] == 2 and record["repeats"] == 0
    assert record["failed_stages"] == ["run", None]
    assert record["stage_ms"] == [{"run": 5.0}, {"run": 4.0}]
    assert record["patch"]["edits"][0]["replace"].startswith("CAST(REPLACE")
    assert len(calls) == 2 and len(chat.calls) == 2


def test_second_prompt_contains_memory(tmp_path):
    incident = make_incident(tmp_path)
    chat, llm = make_llm(tmp_path, [PATCH_1, PATCH_2])
    solve(incident, llm.run_dir, "fake", llm=llm, verify_fn=failing_verify_then_ok([]))
    second_prompt = chat.calls[1][-1]["content"]
    assert "Прошлые попытки" in second_prompt
    assert "Binder Error: price_brl" in second_prompt


def test_repeat_patch_costs_attempt_without_verify(tmp_path):
    incident = make_incident(tmp_path)
    _, llm = make_llm(tmp_path, [PATCH_1, PATCH_1, PATCH_2, PATCH_2, PATCH_2])
    verify_calls = []
    record = solve(incident, llm.run_dir, "fake", llm=llm,
                   verify_fn=failing_verify_then_ok(verify_calls))
    assert record["repeats"] >= 1
    assert len(verify_calls) <= 3


def test_gives_up_after_limit(tmp_path):
    incident = make_incident(tmp_path)
    answers = [PATCH_1, PATCH_2] * 3
    _, llm = make_llm(tmp_path, answers)
    record = solve(incident, llm.run_dir, "fake", llm=llm,
                   verify_fn=lambda incident, patch: VerifierReport(
                       visible_pass=False, failed_stage="tests", error_excerpt="не прошли тесты"))
    assert record["outcome"] == "gave_up"
    assert record["iterations"] <= MAX_ATTEMPTS


def test_incidents_jsonl_is_appended(tmp_path):
    incident = make_incident(tmp_path)
    _, llm = make_llm(tmp_path, [PATCH_1])
    solve(incident, llm.run_dir, "fake", llm=llm, verify_fn=failing_verify_then_ok([]))
    line = json.loads((llm.run_dir / "incidents.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert line["incident_id"] == "inc_01" and line["run_id"] == "trial"
    assert "repeats" in line and "verify_ms" in line


def test_find_repeat_compares_edits():
    patch = __import__("agent.schemas", fromlist=["Patch"]).Patch.model_validate_json(PATCH_1)
    other = __import__("agent.schemas", fromlist=["Patch"]).Patch.model_validate_json(PATCH_2)
    attempts = [Attempt(patch=patch, failed_stage="run")]
    assert find_repeat(attempts, patch) is True
    assert find_repeat(attempts, other) is False


def test_describe_attempts_keeps_full_error_only_for_last():
    patch = __import__("agent.schemas", fromlist=["Patch"]).Patch.model_validate_json(PATCH_1)
    text = describe_attempts([
        Attempt(patch=patch, failed_stage="run", error="первая строка\nвторая строка"),
        Attempt(patch=patch, failed_stage="tests", error="полная\nошибка\nтретьей"),
    ])
    assert "вторая строка" not in text
    assert "третьей" in text
