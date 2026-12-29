"""Запросы к Ollama и запись метрик в runs/<run_id>/llm_calls.jsonl.

Формат метрик задан участником A в docs/METRICS_LOG.md: одна строка JSON на
каждый вызов модели, время в миллисекундах, отсутствующее значение это null.
"""

import hashlib
import json
import os
import time
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel, ValidationError

MODEL = os.environ.get("OLLAMA_MODEL", "qwen2.5-coder:7b")
NUM_CTX = int(os.environ.get("OLLAMA_NUM_CTX", "8192"))
NUM_PREDICT = int(os.environ.get("OLLAMA_NUM_PREDICT", "700"))
TIMEOUT = 300  # секунд на один запрос: если пропала связь с сервером, не ждём вечно

# Ключи разбивки входа: из чего собран промпт (METRICS_LOG.md, раздел context_tokens).
PARTS = ("rules", "log", "report", "schema", "code", "memory")

Chat = Callable[[str, list[dict], int, int, dict | None], tuple[str, dict, float | None]]


def _ms(nanoseconds: int | None) -> float | None:
    return None if nanoseconds is None else nanoseconds / 1e6


def _field(chunk: object, name: str) -> object:
    """Ollama отдаёт объекты, а тесты и старый клиент словари: поддерживаем оба вида."""
    if isinstance(chunk, dict):
        return chunk.get(name)
    return getattr(chunk, name, None)


@lru_cache
def can_think(model: str) -> bool:
    """Умеет ли модель рассуждать: у таких think=False, иначе рассуждения съедят ответ."""
    import ollama

    return "thinking" in (ollama.show(model).capabilities or [])


def ollama_chat(
    model: str,
    messages: list[dict],
    num_ctx: int,
    num_predict: int,
    schema: dict | None = None,
):
    """Один потоковый вызов Ollama: стрим нужен, чтобы честно замерить ttft."""
    import ollama  # ленивый импорт: тесты и fake_llm работают без установленной Ollama

    think = False if can_think(model) else None
    start = time.perf_counter()
    ttft = None
    parts: list[str] = []
    last: object = {}
    looped = False
    try:
        for chunk in ollama.Client(timeout=TIMEOUT).chat(
            model=model,
            messages=messages,
            format=schema or "json",
            think=think,
            options={"temperature": 0, "num_ctx": num_ctx, "num_predict": num_predict},
            stream=True,
            keep_alive="30m",
        ):
            last = chunk
            message = _field(chunk, "message") or {}
            piece = _field(message, "content") or ""
            if piece and ttft is None:
                ttft = (time.perf_counter() - start) * 1000
            parts.append(piece)
    except ollama.ResponseError as error:
        # Маленькая модель зациклилась, и Ollama оборвала ответ. Это негодный ответ, а не сбой:
        # дальше сработает обычный повтор, поломка не пропадёт.
        if "token repeat limit" not in str(error):
            raise
        looped = True
    stats = {
        "load_duration": _field(last, "load_duration"),
        "prompt_eval_duration": _field(last, "prompt_eval_duration"),
        "eval_duration": _field(last, "eval_duration"),
        "prompt_eval_count": _field(last, "prompt_eval_count"),
        "eval_count": _field(last, "eval_count"),
        "done_reason": "repeat" if looped else _field(last, "done_reason"),
    }
    return "".join(parts), stats, ttft


def split_tokens(parts: dict[str, str] | None, prompt_tokens: int | None) -> dict[str, int] | None:
    """Разбить общее число токенов входа по частям промпта пропорционально длине.

    Ollama сообщает только сумму, поэтому это оценка. Без prompt_tokens писать нечего.
    """
    if parts is None or not prompt_tokens:
        return None
    sizes = {name: len(parts.get(name) or "") for name in PARTS}
    total = sum(sizes.values())
    if total == 0:
        return None
    return {name: round(prompt_tokens * size / total) for name, size in sizes.items()}


class JsonLLM:
    """Вызов модели с проверкой схемой и записью метрик. Один повтор на невалидный ответ."""

    def __init__(
        self,
        run_dir: Path | str,
        run_id: str,
        model: str = MODEL,
        num_ctx: int = NUM_CTX,
        num_predict: int = NUM_PREDICT,
        chat: Chat | None = None,
        cache: bool = False,
        retries: int = 1,
        use_schema: bool = False,
    ) -> None:
        self.run_dir = Path(run_dir)
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.run_id = run_id
        self.model = model
        self.num_ctx = num_ctx
        self.num_predict = num_predict
        self.chat = chat or ollama_chat
        # Кэш по умолчанию выключен: прогон для измерений идёт без него (METRICS_LOG.md).
        self.cache = cache
        self.retries = retries
        self.use_schema = use_schema
        self.log_path = self.run_dir / "llm_calls.jsonl"
        self.cache_dir = self.run_dir / "cache"
        self.cache_dir.mkdir(exist_ok=True)

    def _cache_key(self, messages: list[dict]) -> str:
        payload = json.dumps([self.model, self.num_ctx, messages], ensure_ascii=False)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]

    def _log(self, **fields) -> None:
        # Дописываем сразу: если прогон упадёт, метрики сохранятся.
        with self.log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(fields, ensure_ascii=False) + "\n")

    def warmup(self) -> dict:
        """Прогреть модель: первый вызов 7B занимает около 100 секунд. В лог не пишется."""
        started = time.perf_counter()
        self.chat(self.model, [{"role": "user", "content": "ping"}], self.num_ctx, 16, None)
        return {"ms": round((time.perf_counter() - started) * 1000, 1)}

    def ask(
        self,
        answer_cls: type[BaseModel],
        messages: list[dict],
        *,
        incident_id: str,
        iteration: int,
        stage: str,
        parts: dict[str, str] | None = None,
    ) -> tuple[BaseModel | None, dict]:
        """Вернуть разобранный ответ и метрики последнего вызова.

        parts: из чего собран вход, чтобы записать context_tokens.
        """
        schema = answer_cls.model_json_schema() if self.use_schema else None
        key = self._cache_key(messages)
        cache_file = self.cache_dir / f"{key}.json"
        if self.cache and cache_file.exists():
            text = cache_file.read_text(encoding="utf-8")
            parsed = self._parse(answer_cls, text)
            # Из кэша полей времени и токенов нет: они были бы выдуманными.
            self._log(
                run_id=self.run_id, incident_id=incident_id, iteration=iteration,
                stage=stage, model=self.model, num_ctx=self.num_ctx,
                ttft_ms=None, e2e_ms=None, load_ms=None, prompt_eval_ms=None, eval_ms=None,
                prompt_tokens=None, output_tokens=None, done_reason=None,
                context_tokens=None, valid_json=parsed is not None,
                from_cache=True, error=None,
            )
            return parsed, {"from_cache": True, "valid_json": parsed is not None}

        current_messages = list(messages)
        parsed: BaseModel | None = None
        meta: dict = {}
        for attempt in range(self.retries + 1):
            started = time.perf_counter()
            text, stats, ttft = self.chat(
                self.model, current_messages, self.num_ctx, self.num_predict, schema
            )
            e2e_ms = (time.perf_counter() - started) * 1000
            parsed = self._parse(answer_cls, text)
            error = None if parsed is not None else self._error_text(answer_cls, text)
            prompt_tokens = stats.get("prompt_eval_count")
            meta = {
                "from_cache": False,
                "valid_json": parsed is not None,
                "text": text,
                "attempt": attempt + 1,
                "prompt_tokens": prompt_tokens,
                "output_tokens": stats.get("eval_count"),
            }
            self._log(
                run_id=self.run_id, incident_id=incident_id, iteration=iteration,
                stage=stage, model=self.model, num_ctx=self.num_ctx,
                ttft_ms=round(ttft, 1) if ttft is not None else None,
                e2e_ms=round(e2e_ms, 1),
                load_ms=_ms(stats.get("load_duration")),
                prompt_eval_ms=_ms(stats.get("prompt_eval_duration")),
                eval_ms=_ms(stats.get("eval_duration")),
                prompt_tokens=prompt_tokens,
                output_tokens=stats.get("eval_count"),
                done_reason=stats.get("done_reason"),
                context_tokens=split_tokens(parts, prompt_tokens),
                # error — только сбой запроса или таймаут; неверный формат виден в valid_json.
                # У оборванного ответа Ollama не отдаёт счётчики токенов, поэтому это тоже сбой.
                valid_json=parsed is not None, from_cache=False,
                error="модель зациклилась" if stats.get("done_reason") == "repeat" else None,
            )
            if parsed is not None:
                if self.cache:
                    cache_file.write_text(text, encoding="utf-8")
                return parsed, meta
            # Повтор с текстом ошибки: модель видит, что именно не сошлось.
            current_messages = current_messages + [
                {"role": "assistant", "content": text},
                {"role": "user", "content": f"Ответ не прошёл проверку: {error}. Верни только JSON."},
            ]
        return None, meta

    @staticmethod
    def _trim(text: str) -> str:
        """Пояснение в правке ограничено 300 символами: режем его, а не бракуем ответ целиком."""
        if '"rationale"' not in text:
            return text
        try:
            payload = json.loads(text)
        except (ValueError, TypeError):
            return text
        if isinstance(payload, dict) and isinstance(payload.get("rationale"), str):
            payload["rationale"] = payload["rationale"][:300]
            return json.dumps(payload, ensure_ascii=False)
        return text

    @classmethod
    def _parse(cls, answer_cls: type[BaseModel], text: str) -> BaseModel | None:
        try:
            return answer_cls.model_validate_json(cls._trim(text))
        except ValidationError:
            return None
        except ValueError:
            return None

    @staticmethod
    def _error_text(answer_cls: type[BaseModel], text: str) -> str:
        try:
            answer_cls.model_validate_json(text)
        except ValidationError as error:
            first = error.errors()[0]
            return f"{'.'.join(str(p) for p in first['loc'])}: {first['msg']}"
        except ValueError:
            return "ответ не является JSON"
        return "неизвестная ошибка"
