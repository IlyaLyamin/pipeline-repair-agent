"""Запуск копии пайплайна и все проверки, которые видит агент.

Этим пользуется генератор поломок, а дальше будет пользоваться Verifier.
"""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from agent.schemas import Anomaly, VerifierReport
from profiler.stats import find_anomalies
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
    Возвращает отчёт и лог запуска пайплайна.
    """
    work = work.resolve()
    code, data = work / "code", work / "data"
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

    ran, log = call(code / "run.py", "--out", out)
    if not ran:
        return VerifierReport(visible_pass=False, failed_stage="run", error_excerpt=tail(log)), log

    pytest_args = ["-q", "--tb=short", "-p", "no:cacheprovider", "--rootdir", code]
    tests_passed, tests_log = call("-m", "pytest", *pytest_args, code / "tests")
    current = json.loads((out / "stats.json").read_text(encoding="utf-8"))
    baseline = json.loads((ROOT / "baseline" / "stats.json").read_text(encoding="utf-8"))
    anomalies = [Anomaly(**found) for found in find_anomalies(current, baseline, tables)]

    stage = "tests" if not tests_passed else "checks" if anomalies else None
    report = VerifierReport(
        visible_pass=stage is None,
        failed_stage=stage,
        error_excerpt="" if tests_passed else tail(tests_log),
        anomalies=anomalies,
    )
    return report, log


def clean(text: str, *folders: Path) -> str:
    """Убрать из лога то, что меняется от запуска к запуску: пути, адреса объектов, время.

    В traceback остаётся pipeline/stg_items.py, и одинаковые ошибки дают одинаковый текст.
    """
    for folder in folders:
        text = text.replace(str(folder.resolve()) + os.sep, "")
    text = re.sub(r" at 0x[0-9a-fA-F]+", "", text)
    text = re.sub(r" in \d+\.\d+s\b", "", text)
    return text.replace("pipeline" + os.sep, "pipeline/")


def tail(text: str, lines: int = 30) -> str:
    return "\n".join(text.splitlines()[-lines:])
