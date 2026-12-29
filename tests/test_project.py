"""Настраиваемая проверка и приложение целиком, без модели: python -m pytest tests

Агента заменяет tests/fake_agent.py, он предлагает заранее записанную правку.
"""

import json
import time

import duckdb
import pytest

from agent.schemas import CodePatch
from app import engine, storage
from profiler.database import read_stats
from sandbox.project import find_full_paths
from sandbox.settings import PipelineSettings, StatsSettings, written_tables
from sandbox.verifier import verify

LOAD = """import duckdb
con = duckdb.connect("base.duckdb")
con.execute("CREATE OR REPLACE TABLE sales AS SELECT CAST(id AS INTEGER) AS id, "
            "CAST(price AS DOUBLE) AS price FROM read_csv('sales.csv', all_varchar = true)")
"""
TOTAL = """import duckdb
con = duckdb.connect("base.duckdb")
con.execute("CREATE OR REPLACE TABLE total AS SELECT SUM(price) AS total FROM sales")
"""


@pytest.fixture
def place(tmp_path, monkeypatch):
    """Маленький пайплайн из двух шагов и пустое хранилище приложения."""
    monkeypatch.setattr(storage, "DATA", tmp_path / "app data")
    monkeypatch.setenv("PIPELINE_AGENT", "tests.fake_agent")
    monkeypatch.setattr(engine, "open_worker", open_worker)
    folder = tmp_path / "папка с пробелом"
    folder.mkdir()
    (folder / "load.py").write_text(LOAD, encoding="utf-8")
    (folder / "total.py").write_text(TOTAL, encoding="utf-8")
    write_sales(folder, "id,price")
    storage.save_settings("p", make(folder))
    return folder


def open_worker(folder, model):
    """Тот же процесс, но без прогрева модели."""
    import subprocess
    import sys

    code = (
        "import sys; from pathlib import Path; import app.worker as w; "
        "w.warm_up = lambda *a: {'model': 'fake'}; w.main()"
    )
    with open(folder / "worker.log", "w", encoding="utf-8") as log:
        return subprocess.Popen(
            [sys.executable, "-c", code, str(folder), model.name],
            cwd=storage.ROOT,
            stdout=log,
            stderr=subprocess.STDOUT,
        )


def make(folder, **changes):
    values = {
        "name": "Тест",
        "folder": str(folder),
        "tasks": [{"file": "load.py"}, {"file": "total.py"}],
        "editable": ["load.py", "total.py"],
        "db": "base.duckdb",
        "agent": {"model": "7b"},
    }
    return PipelineSettings.model_validate(values | changes)


def write_sales(folder, head, rows=100):
    lines = [head, *(f"{n},{n}.5" for n in range(rows))]
    (folder / "sales.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")


def answer(folder, **values):
    (folder / "answer.json").write_text(json.dumps(values), encoding="utf-8")


def wait():
    deadline = time.time() + 60
    while time.time() < deadline:
        if not engine.busy_with("p"):
            time.sleep(0.2)  # между шагами автоматического режима пайплайн на миг свободен
            if not engine.busy_with("p"):
                return
        time.sleep(0.05)
    raise TimeoutError


def run(**kwargs):
    rid = engine.start_run("p", **kwargs)
    wait()
    return storage.load_run("p", rid)


FIX = {"file": "load.py", "search": "CAST(price AS", "replace": "CAST(cost AS"}


def test_failed_run_is_repaired_and_rolled_back(place):
    assert run()["status"] == "ok"
    healthy = read_stats(place / "base.duckdb")
    write_sales(place, "id,cost")
    broken = run()
    assert broken["status"] == "failed"
    assert [t["status"] for t in broken["tasks"]] == ["failed", "skipped"]
    assert read_stats(place / "base.duckdb") == healthy

    answer(place, edits=[FIX])
    engine.start_repair("p", broken["id"], "7b")
    wait()
    repair = storage.load_run("p", broken["id"])["repair"]
    assert repair["status"] == "proposed", repair
    assert all(row["ok"] for row in repair["checks"])
    assert (place / "load.py").read_text(encoding="utf-8") == LOAD, "до подтверждения не меняем"

    fixed = engine.apply("p", broken["id"])
    wait()
    assert storage.load_run("p", fixed)["status"] == "ok"
    assert "cost" in (place / "load.py").read_text(encoding="utf-8")
    assert storage.load_norm("p").headers["sales.csv"] == ["id", "cost"]
    engine.rollback("p", broken["id"])
    assert storage.load_norm("p").headers["sales.csv"] == ["id", "price"]
    assert (place / "load.py").read_text(encoding="utf-8") == LOAD


def test_silent_duplicates_are_an_anomaly(place):
    run()
    write_sales(place, "id,price", rows=130)
    strange = run()
    assert strange["status"] == "anomaly"
    engine.accept_norm("p")
    assert run()["status"] == "ok"


def test_wrong_patch_does_not_pass(place):
    run()
    write_sales(place, "id,cost")
    broken = run()
    answer(place, edits=[{**FIX, "replace": "CAST('0' AS"}])
    engine.start_repair("p", broken["id"], "7b")
    wait()
    assert storage.load_run("p", broken["id"])["repair"]["status"] == "gave_up"


def test_automatic_mode(place):
    settings = make(place, agent={"model": "7b", "start": "auto", "apply": "auto"})
    storage.save_settings("p", settings)
    run()
    answer(place, edits=[FIX])
    write_sales(place, "id,cost")
    broken = run()
    broken = storage.load_run("p", broken["id"])
    assert broken["repair"]["status"] == "applied"
    assert storage.load_run("p", broken["repair"]["result_run"])["status"] == "ok"


def test_agent_cannot_touch_closed_files(place):
    storage.save_settings("p", make(place, editable=["total.py"]))
    run()
    write_sales(place, "id,cost")
    broken = run()
    folder = place.parent / "incident"
    engine.build_incident("p", broken, storage.load_settings("p"), folder)
    for file in ("load.py", "../папка с пробелом/load.py"):
        report = verify(folder, CodePatch(edits=[{**FIX, "file": file}]))
        assert report.failed_stage == "policy"


def test_changed_code_cannot_be_repaired(place):
    write_sales(place, "id,cost")
    broken = run()
    (place / "load.py").write_text(LOAD + "\n", encoding="utf-8")
    with pytest.raises(engine.Refused):
        engine.start_repair("p", broken["id"], "7b")


def test_full_paths_are_found(place):
    assert find_full_paths(make(place)) == []
    code = f"path = {str(place / 'base.duckdb')!r}"
    (place / "load.py").write_text(code, encoding="utf-8")
    assert find_full_paths(make(place)) == ["load.py"]


def test_limits():
    stats = StatsSettings.model_validate(
        {
            "sum_pct": 10,
            "tables": {
                "t": {"columns": {"a": {"sum_pct": 50}, "b": {"check": False}}},
                "raw": {"check": False},
            },
        }
    )
    assert stats.limit("t", "a", "sum").relative == 0.5
    assert stats.limit("t", "c", "sum").relative == 0.1
    assert stats.limit("t", "b", "sum") is None
    assert stats.limit("raw", None, "row_count") is None


def test_written_tables():
    code = "CREATE OR REPLACE TABLE sales AS SELECT * FROM goods"
    assert written_tables(code, ["sales", "goods", "sales_old"]) == ["sales"]
    assert written_tables("print(1)", ["sales"]) == ["sales"]


def test_nan_counts_as_empty(tmp_path):
    path = tmp_path / "a.duckdb"
    with duckdb.connect(str(path)) as con:
        con.execute("CREATE TABLE t AS SELECT * FROM (VALUES (1.5::DOUBLE), ('nan'), (NULL)) v(x)")
        con.execute('CREATE TABLE "my table" ("a b" INTEGER)')
    stats = read_stats(path)
    assert stats["t"]["null_share"]["x"] == pytest.approx(2 / 3, abs=1e-6)
    assert stats["t"]["sum"]["x"] == 1.5
    assert stats["my table"]["row_count"] == 0
