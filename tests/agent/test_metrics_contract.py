"""Контракт метрик: stage_ms живёт в отчёте, но не уходит ни в промпт, ни в дамп."""

from pipeline_repair.agent.schemas import VerifierReport


def test_stage_ms_is_accepted_from_verifier():
    report = VerifierReport(
        visible_pass=False,
        failed_stage="run",
        stage_ms={"policy": 0.2, "apply": 15.0, "run": 1900.0},
    )
    assert report.stage_ms["run"] == 1900.0


def test_stage_ms_is_hidden_from_dumps():
    report = VerifierReport(visible_pass=True, stage_ms={"run": 1900.0})
    assert "stage_ms" not in report.model_dump()
    assert "stage_ms" not in report.model_dump_json()
