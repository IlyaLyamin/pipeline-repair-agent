"""Запуск копии учебного пайплайна target/ и все проверки, которые видит агент.

Инструмент для чужих проектов сюда не заходит: у него своя проверка, sandbox/project.py.
"""

import csv
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from pipeline_repair.agent.schemas import Anomaly, VerifierReport
from pipeline_repair.profiler.stats import find_anomalies
from pipeline_repair.sandbox.runner import clean, tail, timed
from target.pipeline.load_sources import SOURCES

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
TIMEOUT = 120  # секунд на запуск пайплайна или тестов


def run_checks(
    code_dir: Path, changed_data: Path, work: Path, tables: tuple[str, ...] | None = None
) -> tuple[VerifierReport, str]:
    """Запустить пайплайн из code_dir, тесты и сравнение статистики с нормой.

    changed_data: папка с испорченными CSV, они заменяют файлы из data/raw (её может не быть).
    work: новая временная папка. Код и данные копируются в неё и запускаются там,
          поэтому пайплайн не может случайно прочитать чистые данные из data/raw.
    tables: в каких таблицах искать отклонения, по умолчанию во всех.
    Возвращает отчёт и лог запуска пайплайна. Время этапов лежит в report.stage_ms.
    """
    stage_ms: dict[str, float] = {}
    work = work.resolve()
    code, data = work / "code", work / "data"
    with timed(stage_ms, "prepare"):
        shutil.copytree(code_dir, code, ignore=shutil.ignore_patterns("__pycache__"))
        data.mkdir()
        for name in SOURCES.values():
            changed = changed_data / name
            shutil.copyfile(changed if changed.exists() else RAW / name, data / name)

    out = work / "out"
    env = dict(
        os.environ,
        PIPELINE_RAW_DIR=str(data),
        PIPELINE_OUT=str(out),
        PYTHONUTF8="1",
        PYTHONDONTWRITEBYTECODE="1",
    )

    def call(*args: object) -> tuple[bool, str]:
        try:
            result = subprocess.run(
                [sys.executable, *map(str, args)],
                cwd=code,
                check=False,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=TIMEOUT,
            )
        except subprocess.TimeoutExpired:
            return False, f"TimeoutError: запуск дольше {TIMEOUT} секунд\n"
        return result.returncode == 0, clean(result.stdout, code, work, ROOT)

    with timed(stage_ms, "run"):
        ran, log = call(code / "run.py", "--out", out)
    if not ran:
        report = VerifierReport(
            visible_pass=False, failed_stage="run", error_excerpt=tail(log), stage_ms=stage_ms
        )
        return report, log

    pytest_args = ["-q", "--tb=short", "-p", "no:cacheprovider", "--rootdir", code]
    with timed(stage_ms, "tests"):
        tests_passed, tests_log = call("-m", "pytest", *pytest_args, code / "tests")
    with timed(stage_ms, "checks"):
        current = json.loads((out / "stats.json").read_text(encoding="utf-8"))
        baseline = json.loads((ROOT / "baseline" / "stats.json").read_text(encoding="utf-8"))
        anomalies = [Anomaly(**found) for found in find_anomalies(current, baseline, tables)]

    stage = "tests" if not tests_passed else "checks" if anomalies else None
    report = VerifierReport(
        visible_pass=stage is None,
        failed_stage=stage,
        error_excerpt="" if tests_passed else tail(tests_log),
        anomalies=anomalies,
        stage_ms=stage_ms,
    )
    return report, log


def find_schema_changes(changed_data: Path) -> list[dict]:
    """Вернуть таблицы, у которых изменился набор колонок.

    changed_data: папка с испорченными CSV, остальные файлы берутся из data/raw.
    """
    baseline = json.loads((ROOT / "baseline" / "stats.json").read_text(encoding="utf-8"))
    changes = []
    for table, name in SOURCES.items():
        path = changed_data / name
        with open(path if path.exists() else RAW / name, encoding="utf-8-sig", newline="") as file:
            current = next(csv.reader(file))
        expected = list(baseline[table]["columns"])
        missing = [column for column in expected if column not in current]
        added = [column for column in current if column not in expected]
        if missing or added:
            changes.append({"table": table, "missing": missing, "added": added})
    return changes
