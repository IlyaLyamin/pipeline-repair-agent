"""Где приложение хранит своё состояние. Папки пайплайнов не засоряем.

У установленного инструмента это папка .pipeline-repair в домашней папке пользователя, при запуске
из репозитория app_data/. Своё место можно задать переменной PIPELINE_APP_DATA.

app_data/models.json                      список моделей и адреса Ollama
app_data/pipelines/<id>/settings.json     настройки пайплайна
app_data/pipelines/<id>/norm.json         норма: статистика базы и заголовки CSV
app_data/pipelines/<id>/schedule.json     срок следующего запуска по расписанию
app_data/pipelines/<id>/runs/<id>/        запуск: run.json, before/ (база до него)
    repairs/<номер>/incident/             что видел агент
    repairs/<номер>/logs/                 логи агента по docs/METRICS_LOG.md
    repairs/<номер>/old/                  файлы до правки, для отката
"""

import json
import os
import re
import shutil
import threading
import time
from pathlib import Path

from pydantic import BaseModel

from pipeline_repair.sandbox.project import Norm
from pipeline_repair.sandbox.settings import PipelineSettings

PACKAGE = Path(__file__).resolve().parents[1]
ROOT = PACKAGE.parent
IN_REPO = (ROOT / "pyproject.toml").is_file() and (ROOT / "chaos").is_dir()
HOME = ROOT / "app_data" if IN_REPO else Path.home() / ".pipeline-repair"
DATA = Path(os.environ.get("PIPELINE_APP_DATA") or HOME).resolve()
LOCK = threading.RLock()  # один замок на все файлы: запись и чтение не пересекаются
ID = re.compile(r"[a-z0-9_-]{1,60}")


class NotFound(Exception):
    pass


def write_json(path: Path, value: object) -> None:
    """Сначала пишем рядом, потом подменяем: прерванная запись не испортит старый файл."""
    if isinstance(value, BaseModel):
        value = value.model_dump()
    with LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        draft = path.with_suffix(".tmp")
        draft.write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding="utf-8")
        for attempt in range(20):
            try:
                os.replace(draft, path)
                return
            except PermissionError:
                # Файл на миг может держать антивирус или индексация Windows.
                if attempt == 19:
                    raise
                time.sleep(0.05)


def read_json(path: Path) -> object:
    with LOCK:
        if not path.exists():
            raise NotFound(path.stem)
        return json.loads(path.read_text(encoding="utf-8"))


def read_lines(path: Path) -> list[dict]:
    """JSONL, который ещё может дописывать агент: незаконченную последнюю строку пропускаем."""
    if not path.exists():
        return []
    records = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            break
    return records


def check_id(value: str) -> str:
    if not ID.fullmatch(value):
        raise NotFound(value)
    return value


def pipeline_dir(pid: str) -> Path:
    return DATA / "pipelines" / check_id(pid)


def run_dir(pid: str, rid: str) -> Path:
    return pipeline_dir(pid) / "runs" / check_id(rid)


def list_pipelines() -> list[str]:
    return sorted(path.parent.name for path in (DATA / "pipelines").glob("*/settings.json"))


def new_pipeline_id(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "pipeline"
    pid, number = base, 2
    while pipeline_dir(pid).exists():
        pid, number = f"{base}-{number}", number + 1
    return pid


def load_settings(pid: str) -> PipelineSettings:
    return PipelineSettings.model_validate(read_json(pipeline_dir(pid) / "settings.json"))


def save_settings(pid: str, settings: PipelineSettings) -> None:
    write_json(pipeline_dir(pid) / "settings.json", settings)


def load_norm(pid: str) -> Norm:
    try:
        return Norm.model_validate(read_json(pipeline_dir(pid) / "norm.json"))
    except NotFound:
        return Norm()


def save_norm(pid: str, norm: Norm) -> None:
    write_json(pipeline_dir(pid) / "norm.json", norm)


def list_runs(pid: str) -> list[str]:
    """Новые запуски первыми. Имя начинается со времени, поэтому сортируется само."""
    folder = pipeline_dir(pid) / "runs"
    return sorted((path.parent.name for path in folder.glob("*/run.json")), reverse=True)


def load_run(pid: str, rid: str) -> dict:
    return read_json(run_dir(pid, rid) / "run.json")


def save_run(run: dict) -> None:
    write_json(run_dir(run["pipeline"], run["id"]) / "run.json", run)


def forget_run(pid: str, rid: str) -> None:
    with LOCK:
        shutil.rmtree(run_dir(pid, rid), ignore_errors=True)


def forget_pipeline(pid: str) -> None:
    """Убрать пайплайн из приложения. Папка пользователя остаётся как есть."""
    with LOCK:
        shutil.rmtree(pipeline_dir(pid))
