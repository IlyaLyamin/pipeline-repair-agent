"""Разбор инцидента без LLM: run.log и report.json превращаются в Triage."""

import json
import re
from pathlib import Path

from pipeline_repair.agent.schemas import Triage
from pipeline_repair.sandbox.project import Project, load_project

# Регулярка участника A: имя класса приходит с точкой, например _duckdb.ConversionException.
EXC = re.compile(r"^(?:[\w.]+\.)?(?P<type>\w+(?:Error|Exception)):\s*(?P<msg>.*)$", re.MULTILINE)
FILE_LINE = re.compile(r'File "(?P<file>[^"]+)", line (?P<line>\d+)')

# Таблица результата -> шаг пайплайна. Копия target/pipeline.yaml, менять вместе с ним.
TABLE_STEP = {
    "raw_orders": "load_sources",
    "raw_items": "load_sources",
    "raw_products": "load_sources",
    "raw_categories": "load_sources",
    "stg_orders": "stg_orders",
    "stg_items": "stg_items",
    "mart_daily_category_revenue": "mart_daily_category_revenue",
}

# Сырые таблицы грязные уже на входе, править load_sources нельзя: поломку ищут
# в шаге, который такую таблицу читает. Иначе модель видит только загрузку и сдаётся.
RAW_TABLES = ("raw_orders", "raw_items", "raw_products", "raw_categories")
RAW_CONSUMER = {
    "raw_orders": "stg_orders",
    "raw_items": "stg_items",
    "raw_products": "mart_daily_category_revenue",
    "raw_categories": "mart_daily_category_revenue",
}

# Что искать в тексте ошибки -> класс поломки. Порядок = приоритет.
SIGNS = (
    ("unrecoverable", ("no such file", "cannot open file", "filenotfound", "no files found")),
    ("schema_drift", ("binder error", "does not exist", "referenced column", "candidate bindings")),
    ("type_format", ("conversion error", "could not convert", "invalid input", "cast")),
    ("nulls", ("not null", "constraint", "null value")),
    ("join_fanout", ("duplicate", "fanout")),
    ("filter_time", ("timestamp", "datetime", "timezone", "date")),
)

# Пайплайн не упал: этап из VerifierReport -> что вероятнее всего.
STAGE_HINTS = {
    "run": ("schema_drift", "type_format"),
    "apply": ("schema_drift", "type_format"),
    "tests": ("nulls", "join_fanout", "silent_logic"),
    "checks": ("filter_time", "silent_logic"),
}

# Метрика аномалии -> класс: рост строк это размножение, сдвиг суммы это фильтр или логика.
METRIC_HINTS = {"row_count": "join_fanout", "null_share": "nulls", "sum": "filter_time"}


def _pipeline_location(log: str, project: Project | None = None) -> tuple[str | None, int | None]:
    """Последний файл пайплайна в traceback и номер строки к нему."""
    found = None
    for match in FILE_LINE.finditer(log):
        path = match.group("file").replace("\\", "/")
        if project:
            if path in project.settings.editable:
                found = (path, int(match.group("line")))
        elif "pipeline/" in path:
            found = ("pipeline/" + path.split("pipeline/", 1)[1], int(match.group("line")))
    return found if found else (None, None)


def _step_from_file(path: str | None) -> str | None:
    if not path:
        return None
    return Path(path).stem


def _script_of_table(project: Project | None, tables: list[str], code: Path | None) -> str | None:
    """Какой скрипт проекта меняет таблицу с аномалией: имена файлов у проекта любые."""
    if not project or not tables:
        return None
    for name in project.settings.editable:
        try:
            text = ((code or Path()) / name).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for table in tables:
            if re.search(rf"(?<!\w){re.escape(table)}(?!\w)", text, re.IGNORECASE):
                return name
    return project.settings.editable[0] if project.settings.editable else None


def _add(candidates: list[str], values) -> None:
    for value in values:
        if value and value not in candidates:
            candidates.append(value)


def triage_from_text(
    log: str,
    report: dict | None = None,
    project: Project | None = None,
    code: Path | None = None,
) -> Triage:
    """Собрать Triage. report нужен для тихих поломок, где traceback отсутствует."""
    candidates: list[str] = []
    report = report or {}
    failed_stage = report.get("failed_stage")

    matches = list(EXC.finditer(log))
    exception_type = matches[-1].group("type") if matches else None
    message = matches[-1].group("msg").lower() if matches else ""
    haystack = f"{exception_type or ''} {message}".lower()

    for name, signs in SIGNS:
        if any(sign in haystack for sign in signs):
            _add(candidates, [name])

    file, line = _pipeline_location(log, project)
    step = _step_from_file(file)

    anomalies = report.get("anomalies") or []
    _add(candidates, [METRIC_HINTS.get(anomaly.get("metric")) for anomaly in anomalies])
    _add(candidates, STAGE_HINTS.get(failed_stage, ()))

    if exception_type is None:
        # Тихая поломка: пайплайн отработал, ошибки нет. Маркер, чтобы Triage не падал.
        exception_type = "SilentAnomaly"
        tables = [anomaly.get("table") for anomaly in anomalies if anomaly.get("table")]
        table = next((name for name in tables if name not in RAW_TABLES), None)
        if table is None:
            table = next((RAW_CONSUMER[name] for name in tables if name in RAW_CONSUMER), None)
        if project:
            # У проекта таблицу ищут по коду: хардкод таблиц учебного пайплайна тут не годится.
            file = file or _script_of_table(project, tables, code)
            step = step or _step_from_file(file)
        else:
            step = step or TABLE_STEP.get(table)
            file = file or (f"pipeline/{step}.py" if step else None)

    return Triage(
        step=step,
        exception_type=exception_type,
        file=file,
        line=line,
        class_candidates=candidates[:7],
    )


def triage_from_incident(incident_dir: Path | str, project: Project | None = None) -> Triage:
    """Разобрать инцидент из папки: run.log и (если есть) report.json."""
    incident = Path(incident_dir)
    project = project if project is not None else load_project(incident)
    log_path = incident / "run.log"
    log = log_path.read_text(encoding="utf-8", errors="replace") if log_path.exists() else ""
    report_path = incident / "report.json"
    report = (
        json.loads(report_path.read_text(encoding="utf-8")) if report_path.exists() else None
    )
    return triage_from_text(log, report, project, Path(incident_dir) / "broken")
