"""Скрытая проверка по хешам. Нужна только в тестах, где правильный ответ известен заранее.

Её подключают chaos/generate.py и experiments/run_eval.py. Verifier и приложение этот модуль
не импортируют: в настоящей работе эталона нет, и сверять хеши не с чем.
"""

import json
from pathlib import Path

from oracle.hashing import hash_run
from pipeline_repair.profiler.stats import RESULT_TABLES

REFERENCE = Path(__file__).resolve().parent / "reference_hashes.json"


def matches_reference(out: Path) -> bool:
    """Таблицы результата из папки запуска полностью совпали с эталонными."""
    reference = json.loads(REFERENCE.read_text(encoding="utf-8"))
    hashes = hash_run(out)
    return all(hashes.get(table) == reference[table] for table in RESULT_TABLES)
