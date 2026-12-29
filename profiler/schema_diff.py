"""Сравнение схем: какие колонки пропали или появились в исходных CSV.

Сверяются только имена колонок с нормой из baseline/stats.json, сами данные не читаются.
"""

import csv
import json
from pathlib import Path

from sandbox.runner import RAW, ROOT
from target.pipeline.load_sources import SOURCES


def compare_headers(expected: dict[str, list[str]], current: dict[str, list[str]]) -> list[dict]:
    """То же для любого пайплайна: заголовки CSV при удачном запуске и сейчас."""
    changes = []
    for file, columns in expected.items():
        now = current.get(file, [])
        missing = [column for column in columns if column not in now]
        added = [column for column in now if column not in columns]
        if missing or added:
            changes.append({"table": file, "missing": missing, "added": added})
    return changes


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
