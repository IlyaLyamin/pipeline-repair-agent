"""Запуск и проверка любого пайплайна по его настройкам.

Одна и та же функция check_project работает и для настоящего запуска, и для проверки правки
агента на копии, поэтому оба результата можно сравнивать.
"""

import csv
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from pydantic import BaseModel

from pipeline_repair.agent.schemas import Anomaly, VerifierReport
from pipeline_repair.profiler.database import DatabaseError, read_stats
from pipeline_repair.profiler.stats import compare, to_anomalies
from pipeline_repair.sandbox.runner import clean, tail, timed
from pipeline_repair.sandbox.settings import PipelineSettings, Task, written_tables

SKIPPED = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".ipynb_checkpoints",
    ".idea",
    ".vscode",
}
# Библиотеки, через которые скрипт меняет что-то вне папки: копия от этого не защищает.
OUTSIDE = re.compile(
    r"^\s*(?:import|from)\s+(psycopg2?|asyncpg|sqlalchemy|pymysql|MySQLdb|mysql|pyodbc|oracledb"
    r"|cx_Oracle|clickhouse_\w+|pymongo|redis|snowflake|boto3|s3fs|gcsfs|google\.cloud|azure"
    r"|kafka|confluent_kafka|requests|httpx|aiohttp|paramiko)\b",
    re.MULTILINE,
)
CODE = (".py", ".sql", ".yaml", ".yml", ".toml", ".ini", ".json", ".env")


class ProjectError(Exception):
    """Проверка невозможна из-за настроек или файлов. Текст показываем пользователю."""


class Norm(BaseModel):
    """С чем сравниваем: статистика базы и заголовки CSV после удачного запуска."""

    saved: str = ""
    run_id: str = ""
    stats: dict = {}
    headers: dict[str, list[str]] = {}


class Project(BaseModel):
    """Всё, что нужно проверке правки. Лежит в папке поломки как project.json."""

    settings: PipelineSettings
    files: list[str]  # какие скрипты запускались, их же запускает проверка
    norm: Norm
    db: str = ""  # копия базы до запуска, от папки поломки; пусто: базы ещё не было


def load_project(incident: Path) -> Project | None:
    """None у поломок учебного пайплайна: у них нет project.json."""
    path = incident / "project.json"
    if not path.exists():
        return None
    return Project.model_validate_json(path.read_text(encoding="utf-8"))


# Файлы и база


def list_files(folder: Path, suffixes: tuple[str, ...]) -> list[str]:
    """Файлы проекта с нужным расширением, без виртуального окружения и кэшей."""
    found = []
    for root, folders, names in os.walk(folder):
        folders[:] = sorted(name for name in folders if name not in SKIPPED)
        for name in sorted(names):
            if name.lower().endswith(suffixes):
                found.append((Path(root) / name).relative_to(folder).as_posix())
    return found


def copy_folder(settings: PipelineSettings, target: Path) -> None:
    """Скопировать папку пайплайна без базы и окружения."""
    db = settings.db_path.resolve() if settings.db_path else None
    skipped_files = {db, Path(f"{db}.wal")} if db else set()

    def ignore(folder: str, names: list[str]) -> set[str]:
        place = Path(folder).resolve()
        return {name for name in names if name in SKIPPED or place / name in skipped_files}

    shutil.copytree(settings.root, target, ignore=ignore)


def copy_db(source: Path, target: Path) -> bool:
    """Скопировать базу вместе с журналом .wal. False, если базы нет, тогда нет и копии."""
    for end in ("", ".wal"):
        Path(f"{target}{end}").unlink(missing_ok=True)
    if not source.exists():
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)
    wal = Path(f"{source}.wal")
    if wal.exists():
        shutil.copyfile(wal, f"{target}.wal")
    return True


def place_db(settings: PipelineSettings, code: Path) -> Path | None:
    """Где в копии папки должна лежать база, чтобы скрипты нашли её сами."""
    if not settings.db_path:
        return None
    db, root = settings.db_path.resolve(), settings.root.resolve()
    if db.is_relative_to(root):
        return code / db.relative_to(root)
    # База вне папки: скрипт узнаёт её путь только из переменной PIPELINE_DB.
    return code.parent / "outside" / db.name


def find_full_paths(settings: PipelineSettings) -> list[str]:
    """Файлы, где папка или база записаны полным путём.

    Такой скрипт и в копии работал бы с настоящими данными, поэтому проверять его нельзя.
    """
    targets = [settings.root.resolve()]
    if settings.db_path:
        targets.append(settings.db_path.resolve())
    needles = {str(path).replace("\\", "/").lower() for path in targets}
    found = []
    for file in list_files(settings.root, CODE):
        text = (settings.root / file).read_text(encoding="utf-8", errors="replace")
        text = text.replace("\\\\", "/").replace("\\", "/").lower()
        if any(needle in text for needle in needles):
            found.append(file)
    if settings.db_path and not settings.db_path.resolve().is_relative_to(settings.root.resolve()):
        code = "".join(
            (settings.root / file).read_text(encoding="utf-8", errors="replace")
            for file in list_files(settings.root, (".py",))
        )
        if "PIPELINE_DB" not in code and not found:
            found.append("PIPELINE_DB")
    return found


def find_outside(settings: PipelineSettings) -> list[str]:
    """Библиотеки в запускаемых скриптах, которые ходят в чужие базы, облако или сеть."""
    found = set()
    for file in settings.files:
        path = settings.root / file
        if path.is_file():
            found |= set(OUTSIDE.findall(path.read_text(encoding="utf-8", errors="replace")))
    return sorted(found)


def read_headers(folder: Path) -> dict[str, list[str]]:
    """Имена колонок всех CSV в папке. Сами данные не читаем."""
    headers = {}
    for file in list_files(folder, (".csv",)):
        with open(folder / file, encoding="utf-8-sig", errors="replace", newline="") as source:
            line = source.readline()
        delimiter = max(",;\t|", key=line.count)
        headers[file] = next(csv.reader([line], delimiter=delimiter), [])
    return headers


# Запуск


class TaskResult(BaseModel):
    file: str
    status: str = "waiting"  # waiting, running, ok, failed, skipped
    ms: float | None = None
    log: str = ""


class Outcome(BaseModel):
    """Результат запуска: короткий отчёт для агента и подробности для приложения."""

    report: VerifierReport
    tasks: list[TaskResult]
    checks: list[dict] = []  # все сверенные числа, а не только отклонения
    tests_log: str = ""
    stats: dict | None = None
    note: str = ""  # почему статистику не сверяли


def python_of(settings: PipelineSettings) -> str:
    return settings.python or sys.executable


def script_env(db: Path | None) -> dict[str, str]:
    """Переменные для скриптов пользователя: без путей, которые нужны только приложению."""
    env = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    before = env.pop("PIPELINE_OLD_PYTHONPATH", None)
    if before is not None:
        env.pop("PYTHONPATH", None)
        if before:
            env["PYTHONPATH"] = before
    env.pop("PIPELINE_DB", None)
    if db:
        env["PIPELINE_DB"] = str(db)
    return env


def find_python(folder: Path) -> str:
    """Python из окружения проекта: ищем .venv и venv в папке и выше, до корня репозитория."""
    for place in [folder, *folder.parents][:5]:
        for name in (".venv", "venv"):
            for python in ("Scripts/python.exe", "bin/python"):
                if (place / name / "pyvenv.cfg").is_file() and (place / name / python).is_file():
                    return str(place / name / python)
        if (place / ".git").exists():
            break
    return ""


def has_pytest(python: str) -> bool:
    command = [python or sys.executable, "-c", "import pytest"]
    try:
        done = subprocess.run(
            command, env=script_env(None), capture_output=True, check=False, timeout=60
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0


def call(settings: PipelineSettings, args: list[str], code: Path, db: Path | None):
    env = script_env(db)
    try:
        result = subprocess.run(
            [python_of(settings), *args],
            cwd=code,
            check=False,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=settings.timeout,
        )
    except subprocess.TimeoutExpired:
        return False, f"TimeoutError: запуск дольше {settings.timeout} секунд\n"
    except OSError as error:
        return False, f"Не удалось запустить Python: {error}\n"
    return result.returncode == 0, clean(result.stdout, code, code.parent)


def tables_of(settings: PipelineSettings, files: list[str], norm: Norm, code: Path) -> list[str]:
    """Какие таблицы сверять. Один скрипт отвечает только за те, которые меняет сам."""
    tables = list(norm.stats)
    if set(files) == set(settings.files):
        return tables
    text = "\n".join(
        (code / file).read_text(encoding="utf-8", errors="replace")
        for file in files
        if (code / file).is_file()
    )
    return written_tables(text, tables)


def check_project(
    settings: PipelineSettings,
    files: list[str],
    norm: Norm,
    code: Path,
    db: Path | None,
    tables: list[str] | None = None,
    on_change: Callable[[list[TaskResult], str], None] = lambda tasks, stage: None,
) -> Outcome:
    """Запустить скрипты в папке code, затем тесты и сверку статистики базы db с нормой."""
    stage_ms: dict[str, float] = {}
    tasks = [TaskResult(file=file) for file in files]
    options = {task.file: task for task in settings.tasks}

    def finish(stage: str | None, **details: object) -> Outcome:
        extra = {key: details.pop(key) for key in ("error_excerpt", "anomalies") if key in details}
        report = VerifierReport(
            visible_pass=stage is None, failed_stage=stage, stage_ms=stage_ms, **extra
        )
        return Outcome(report=report, tasks=tasks, **details)

    with timed(stage_ms, "run"):
        for number, result in enumerate(tasks):
            result.status = "running"
            on_change(tasks, "run")
            start = time.perf_counter()
            args = shlex.split(options.get(result.file, Task(file=result.file)).args)
            passed, result.log = call(settings, [result.file, *args], code, db)
            result.ms = round((time.perf_counter() - start) * 1000, 1)
            result.status = "ok" if passed else "failed"
            if not passed:
                for later in tasks[number + 1 :]:
                    later.status = "skipped"
                on_change(tasks, "run")
                break
            on_change(tasks, "run")
    if tasks[-1].status != "ok":
        failed = next(task for task in tasks if task.status == "failed")
        return finish("run", error_excerpt=f"Step {failed.file} failed:\n{tail(failed.log)}")

    tests_log = ""
    if settings.tests:
        on_change(tasks, "tests")
        with timed(stage_ms, "tests"):
            args = ["-m", "pytest", "-q", "--tb=short", "-p", "no:cacheprovider"]
            passed, tests_log = call(
                settings, [*args, "--rootdir", str(code), settings.tests], code, db
            )
        if not passed:
            return finish("tests", error_excerpt=tail(tests_log), tests_log=tests_log)

    if not db:
        return finish(None, tests_log=tests_log, note="Путь к базе не задан.")
    on_change(tasks, "checks")
    with timed(stage_ms, "checks"):
        try:
            current = read_stats(db)
        except DatabaseError as error:
            message = clean(str(error), code, code.parent)
            return finish("checks", error_excerpt=message, tests_log=tests_log)
        if not settings.stats.enabled:
            note = "Сверка статистики выключена в настройках."
            return finish(None, tests_log=tests_log, stats=current, note=note)
        if tables is None:
            tables = tables_of(settings, files, norm, code)
        tables = [table for table in tables if table in norm.stats]
        if not tables:
            note = "Нормы для этих таблиц ещё нет, сравнивать не с чем."
            return finish(None, tests_log=tests_log, stats=current, note=note)
        rows = compare(current, norm.stats, tuple(tables), settings.stats.limit, True)
    anomalies = [Anomaly(**found) for found in to_anomalies(rows)]
    return finish(
        "checks" if anomalies else None,
        anomalies=anomalies,
        tests_log=tests_log,
        checks=rows,
        stats=current,
    )


def verify_project(incident: Path, project: Project, code: Path) -> VerifierReport:
    """Проверить копию с уже применённой правкой. Подробности остаются в last_check.json."""
    settings = project.settings
    stage_ms: dict[str, float] = {}
    with timed(stage_ms, "prepare"):
        db = place_db(settings, code)
        if db and project.db:
            copy_db(incident / project.db, db)
    # Таблицы берём по исходному коду: правка не должна менять то, что проверяется.
    tables = tables_of(settings, project.files, project.norm, incident / "broken")
    outcome = check_project(settings, project.files, project.norm, code, db, tables)
    outcome.report.stage_ms = {**stage_ms, **outcome.report.stage_ms}
    (incident / "last_check.json").write_text(
        json.dumps(outcome.model_dump(), ensure_ascii=False), encoding="utf-8"
    )
    return outcome.report
