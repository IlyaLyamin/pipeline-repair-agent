"""Настраиваемая проверка и приложение целиком, без модели: python -m pytest tests

Агента заменяет tests/fake_agent.py, он предлагает заранее записанную правку.
"""

import json
import sys
import time
from datetime import datetime, timedelta

import duckdb
import pytest

from pipeline_repair.agent.schemas import CodePatch
from pipeline_repair.app import engine, scheduler, server, storage
from pipeline_repair.profiler.database import read_stats
from pipeline_repair.sandbox.project import (
    find_full_paths,
    find_outside,
    find_python,
    script_env,
)
from pipeline_repair.sandbox.settings import (
    PipelineSettings,
    Schedule,
    StatsSettings,
    written_tables,
)
from pipeline_repair.sandbox.verifier import verify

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

    code = (
        "import sys; from pathlib import Path; import pipeline_repair.app.worker as w; "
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


def test_outside_libraries_are_found(place):
    assert find_outside(make(place)) == []
    (place / "total.py").write_text("import os\nfrom sqlalchemy import text\n", encoding="utf-8")
    assert find_outside(make(place)) == ["sqlalchemy"]


def test_project_python_is_found(tmp_path):
    folder = tmp_path / "repo" / "etl"
    folder.mkdir(parents=True)
    (tmp_path / "repo" / ".git").mkdir()
    python = tmp_path / "repo" / ".venv" / "Scripts" / "python.exe"
    python.parent.mkdir(parents=True)
    python.touch()
    assert find_python(folder) == "", "без pyvenv.cfg это не окружение"
    (tmp_path / "repo" / ".venv" / "pyvenv.cfg").touch()
    assert find_python(folder) == str(python)


def test_scripts_do_not_get_app_paths(monkeypatch):
    monkeypatch.setenv("PYTHONPATH", "app")
    monkeypatch.setenv("PIPELINE_OLD_PYTHONPATH", "")
    assert "PYTHONPATH" not in script_env(None)
    monkeypatch.setenv("PIPELINE_OLD_PYTHONPATH", "mine")
    assert script_env(None)["PYTHONPATH"] == "mine"


def test_tests_need_pytest(place, monkeypatch):
    (place / "tests").mkdir()
    settings = make(place, tests="tests").model_dump()
    assert server.check_settings(settings).tests == "tests"
    monkeypatch.setattr(server, "has_pytest", lambda python: False)
    with pytest.raises(engine.Refused, match="pytest"):
        server.check_settings(settings)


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


# Расписание

DAILY = Schedule(kind="daily", time="06:00", days=[0, 4])
HOURLY = {"kind": "interval", "minutes": 60}


def plan(folder, now, **changes):
    storage.save_settings("p", make(folder, schedule=HOURLY, **changes))
    scheduler.check("p", now)
    return datetime.fromisoformat(scheduler.read("p")["next"])


def scheduled():
    runs = [storage.load_run("p", rid) for rid in storage.list_runs("p")]
    return [run for run in runs if run["trigger"] == "schedule"]


def test_next_time():
    monday = datetime(2026, 12, 28, 5, 59)
    assert scheduler.next_time(DAILY, monday) == datetime(2026, 12, 28, 6, 0)
    assert scheduler.next_time(DAILY, datetime(2026, 12, 28, 6, 0)) == datetime(2027, 1, 1, 6, 0)
    once = DAILY.model_copy(update={"days": [0]})
    assert scheduler.next_time(once, datetime(2026, 12, 28, 6, 0)) == datetime(2027, 1, 4, 6, 0)
    for wrong in ({"time": "25:00"}, {"days": []}, {"days": [7]}, {"minutes": 0}):
        with pytest.raises(ValueError):
            Schedule.model_validate({"kind": "daily", **wrong})


def test_schedule_starts_pipeline_once(place):
    now = datetime(2026, 12, 29, 12, 0)
    due = plan(place, now)
    assert due == now + timedelta(hours=1)
    scheduler.check("p", due - timedelta(seconds=1))
    assert not scheduled()
    scheduler.check("p", due + timedelta(seconds=2))
    scheduler.check("p", due + timedelta(seconds=4))
    wait()
    assert [run["status"] for run in scheduled()] == ["ok"]
    assert scheduler.read("p")["next"] == "2026-12-29T14:00:00", "срок не сползает"

    storage.save_settings("p", make(place))
    scheduler.check("p", due + timedelta(hours=1))
    assert scheduler.read("p") == {} and len(scheduled()) == 1


def test_missed_and_busy_runs_are_skipped(place):
    now = datetime(2026, 12, 29, 12, 0)
    due = plan(place, now)
    scheduler.check("p", due + timedelta(hours=5))
    assert "закрыто" in scheduler.read("p")["note"]
    due = datetime.fromisoformat(scheduler.read("p")["next"])
    assert due == now + timedelta(hours=7)
    engine.take("p", "идёт запуск")
    scheduler.check("p", due)
    engine.release("p")
    assert "идёт запуск" in scheduler.read("p")["note"]
    assert not scheduled()


def test_schedule_waits_for_decision(place):
    run()
    write_sales(place, "id,cost")
    broken = run()
    answer(place, edits=[FIX])
    engine.start_repair("p", broken["id"], "7b")
    wait()
    due = plan(place, datetime(2026, 12, 29, 12, 0))
    scheduler.check("p", due)
    assert "ждёт вашего решения" in scheduler.read("p")["note"]
    assert not scheduled()
    engine.reject("p", broken["id"])
    scheduler.check("p", due + timedelta(hours=1))
    wait()
    assert len(scheduled()) == 1
    assert scheduler.read("p")["note"] == ""


def test_schedule_repairs_and_does_not_repeat_failed_agent(place):
    agent = {"model": "7b", "start": "auto", "apply": "auto"}
    run()
    write_sales(place, "id,cost")
    answer(place, edits=[{**FIX, "replace": "CAST('0' AS"}])
    due = plan(place, datetime(2026, 12, 29, 12, 0), agent=agent)
    for hour in range(3):
        scheduler.check("p", due + timedelta(hours=hour))
        wait()
    last, middle, first = scheduled()
    assert first["repair"]["status"] == "gave_up"
    assert middle["repair"] is None and last["repair"] is None
    assert "уже разбирали" in last["repair_refused"]

    write_sales(place, "id,price")
    scheduler.check("p", due + timedelta(hours=3))
    wait()
    write_sales(place, "id,cost")
    answer(place, edits=[FIX])
    scheduler.check("p", due + timedelta(hours=4))
    wait()
    assert scheduled()[0]["repair"]["status"] == "applied"
    assert storage.load_run("p", storage.list_runs("p")[0])["status"] == "ok"


def test_old_scheduled_runs_are_removed(place, monkeypatch):
    monkeypatch.setattr(scheduler, "KEEP", 1)
    kept = run()["id"]
    due = plan(place, datetime(2026, 12, 29, 12, 0))
    for hour in range(3):
        scheduler.check("p", due + timedelta(hours=hour))
        wait()
    assert len(scheduled()) == 1
    assert kept in storage.list_runs("p"), "запуски человека не удаляем"
