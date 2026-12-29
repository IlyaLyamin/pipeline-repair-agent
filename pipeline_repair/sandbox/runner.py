"""Общее для всех проверок: замер времени и чистка логов."""

import os
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def timed(stage_ms: dict[str, float], stage: str) -> Iterator[None]:
    """Записать в stage_ms длительность блока в миллисекундах, даже если он упал с ошибкой."""
    start = time.perf_counter()
    try:
        yield
    finally:
        stage_ms[stage] = round((time.perf_counter() - start) * 1000, 1)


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
