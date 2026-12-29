"""Агент без модели для тестов: предлагает правку из answer.json в папке пайплайна."""

import json

from pipeline_repair.agent.schemas import CodePatch
from pipeline_repair.sandbox.verifier import verify

NUM_CTX = 8192


def solve(incident, run_dir, model):
    answer = json.loads((incident / "broken" / "answer.json").read_text(encoding="utf-8"))
    patch = CodePatch(edits=answer["edits"])
    report = verify(incident, patch)
    record = {
        "outcome": "fixed" if report.visible_pass else "gave_up",
        "patch": patch.model_dump(),
    }
    (run_dir / "incidents.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")
