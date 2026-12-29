"""Список моделей и проверка, какие из них сейчас отвечают."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import ollama
from pydantic import BaseModel, Field

from pipeline_repair.app import storage

LOCAL = "http://127.0.0.1:11434"
FRESH = 8  # секунд не спрашиваем Ollama повторно


class Model(BaseModel):
    key: str = Field(pattern=r"^[a-z0-9_-]{1,40}$")
    title: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1)  # имя в Ollama
    host: str = ""  # пусто: Ollama на этом компьютере


DEFAULT = [
    Model(key="3b", title="Qwen 3B", name="qwen2.5-coder:3b"),
    Model(key="7b", title="Qwen 7B", name="qwen2.5-coder:7b"),
    # Нужна видеокарта примерно с 24 ГБ. Адрес другого компьютера: страница «Модели».
    Model(key="35b", title="Qwen 35B", name="qwen4:35b-a3b"),
]
_state: dict = {"time": -FRESH - 1.0, "value": {}}
_checking = threading.Lock()


def load() -> list[Model]:
    try:
        return [Model.model_validate(m) for m in storage.read_json(storage.DATA / "models.json")]
    except storage.NotFound:
        return DEFAULT


def save(models: list[Model]) -> None:
    if len({model.key for model in models}) != len(models) or not models:
        raise ValueError("Нужна хотя бы одна модель, и ключи не должны повторяться")
    storage.write_json(storage.DATA / "models.json", [model.model_dump() for model in models])
    _state["time"] = -FRESH - 1.0


def find(key: str) -> Model:
    models = {model.key: model for model in load()}
    if key not in models:
        raise ValueError("Выберите модель")
    return models[key]


def _ask(host: str) -> list[str] | None:
    """Скачанные модели по этому адресу или None, если он не отвечает."""
    try:
        return [m.model for m in ollama.Client(host=host or LOCAL, timeout=2.5).list().models]
    except Exception:  # noqa: BLE001
        return None


def _refresh(hosts: set[str]) -> None:
    try:
        with ThreadPoolExecutor(len(hosts)) as pool:
            _state["value"] = dict(zip(hosts, pool.map(_ask, hosts), strict=True))
        _state["time"] = time.monotonic()
    finally:
        _checking.release()


def with_status() -> list[dict]:
    """Модели и их состояние: ready, absent (не скачана), offline (нет связи) или checking.

    Ответа Ollama не ждём: выключенный сервер молчит пару секунд, и страница бы замирала.
    """
    models = load()
    if time.monotonic() - _state["time"] > FRESH and _checking.acquire(blocking=False):
        threading.Thread(target=_refresh, args=({m.host for m in models},), daemon=True).start()
    answers = _state["value"]

    def status(model: Model) -> str:
        if model.host not in answers:
            return "checking"
        names = answers.get(model.host)
        if names is None:
            return "offline"
        return "ready" if model.name in names or f"{model.name}:latest" in names else "absent"

    return [{**model.model_dump(), "status": status(model)} for model in models]
