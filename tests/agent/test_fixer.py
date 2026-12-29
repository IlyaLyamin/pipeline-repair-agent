"""Фиксер: патч из ответа модели и память прошлых попыток в промпте."""

import json

from pipeline_repair.agent.context import load
from pipeline_repair.agent.fake_llm import FakeChat
from pipeline_repair.agent.fixer import propose
from pipeline_repair.agent.llm import JsonLLM
from pipeline_repair.agent.memory import Attempt
from pipeline_repair.agent.schemas import Diagnosis, Patch

DIAGNOSIS = Diagnosis(
    category="type_format",
    file="pipeline/stg_items.py",
    line_start=10,
    line_end=12,
    root_cause="в цене запятая вместо точки",
    confidence=0.7,
    recoverable=True,
)

PATCH = {
    "edits": [
        {"file": "pipeline/stg_items.py", "search": "CAST(price AS", "replace": "CAST(REPLACE(price, ',', '.') AS"}
    ],
    "rationale": "источник отдаёт запятую",
}


def make_llm(run_dir, answers):
    chat = FakeChat([answer if isinstance(answer, str) else json.dumps(answer) for answer in answers])
    return chat, JsonLLM(run_dir, "trial", chat=chat)


def test_propose_returns_patch(incident, run_dir):
    _, llm = make_llm(run_dir, [PATCH])
    patch, messages, meta = propose(DIAGNOSIS, load(incident), [], llm, 1)
    assert patch.edits[0].search == "CAST(price AS"
    assert "в цене запятая" in messages[0]["content"]
    assert meta["valid_json"] is True


def test_propose_passes_memory_of_previous_attempt(incident, run_dir):
    _, llm = make_llm(run_dir, [PATCH])
    previous = [Attempt(patch=Patch(edits=[{"file": "pipeline/stg_orders.py", "search": "a", "replace": "b"}]), failed_stage="tests", error="упал тест")]
    _, messages, _ = propose(DIAGNOSIS, load(incident), previous, llm, 2)
    assert "Прошлые попытки" in messages[0]["content"]
    assert "упал тест" in messages[0]["content"]


def test_propose_returns_none_on_invalid_json(incident, run_dir):
    chat, llm = make_llm(run_dir, ["мусор", "тоже мусор"])
    patch, _, meta = propose(DIAGNOSIS, load(incident), [], llm, 1)
    assert patch is None
    assert meta["text"] == "тоже мусор"
    assert len(chat.calls) == 2


def test_propose_logs_fix_stage(incident, run_dir):
    _, llm = make_llm(run_dir, [PATCH])
    propose(DIAGNOSIS, load(incident), [], llm, 3)
    row = json.loads((run_dir / "llm_calls.jsonl").read_text().splitlines()[0])
    assert row["stage"] == "fix"
    assert row["iteration"] == 3
    assert "code" in row["context_tokens"]
