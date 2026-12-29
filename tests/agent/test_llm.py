"""JsonLLM: проверка схемой, один повтор, запись метрик в llm_calls.jsonl."""

import json

from pipeline_repair.agent.fake_llm import FakeChat
from pipeline_repair.agent.llm import JsonLLM, can_think
from pipeline_repair.agent.schemas import Diagnosis

GOOD = json.dumps({
    "category": "schema_drift",
    "file": "pipeline/stg_items.py",
    "line_start": 8,
    "line_end": 12,
    "root_cause": "колонку price переименовали в price_brl",
    "confidence": 0.8,
    "recoverable": True,
})

BAD = json.dumps({"category": "null_rate", "file": "stg_items.py"})


def make(tmp_path, answers, **kw):
    chat = FakeChat(answers)
    llm = JsonLLM(tmp_path / "runs", "test_run", chat=chat, **kw)
    return chat, llm


PARTS = {"rules": "x" * 100, "log": "y" * 200, "code": "z" * 700}


def read_log(tmp_path):
    lines = (tmp_path / "runs" / "llm_calls.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


def ask(llm):
    return llm.ask(
        Diagnosis,
        [{"role": "user", "content": "поставь диагноз"}],
        incident_id="inc_01",
        iteration=1,
        stage="diagnose",
    )


def test_valid_answer_is_parsed_and_logged(tmp_path):
    chat, llm = make(tmp_path, [GOOD])
    diagnosis, meta = ask(llm)
    assert isinstance(diagnosis, Diagnosis)
    assert meta["valid_json"] is True and len(chat.calls) == 1

    line = read_log(tmp_path)[0]
    assert line["stage"] == "diagnose" and line["valid_json"] is True
    assert line["from_cache"] is False and line["error"] is None
    assert line["output_tokens"] == 90 and line["done_reason"] == "stop"
    assert line["load_ms"] == 40.0 and line["eval_ms"] == 3000.0
    assert line["ttft_ms"] is not None and line["e2e_ms"] is not None


def test_invalid_answer_gets_one_retry(tmp_path):
    chat, llm = make(tmp_path, [BAD, GOOD])
    diagnosis, meta = ask(llm)
    assert isinstance(diagnosis, Diagnosis)
    assert meta["valid_json"] is True and len(chat.calls) == 2
    # Второй запрос содержит текст ошибки, чтобы модель видела, что не сошлось.
    assert "не прошёл проверку" in chat.calls[1][-1]["content"]

    first, second = read_log(tmp_path)
    # error только про сбой запроса: неверный формат виден в valid_json.
    assert first["valid_json"] is False and first["error"] is None
    assert second["valid_json"] is True


def test_gives_up_after_retries(tmp_path):
    _, llm = make(tmp_path, [BAD, BAD])
    diagnosis, meta = ask(llm)
    assert diagnosis is None and meta["valid_json"] is False
    assert len(read_log(tmp_path)) == 2


def test_cache_is_off_by_default(tmp_path):
    # Прогон для измерений идёт без кэша: иначе метрики занижены.
    chat, llm = make(tmp_path, [GOOD, GOOD])
    ask(llm)
    ask(llm)
    assert len(chat.calls) == 2


def test_context_tokens_splits_prompt_by_parts(tmp_path):
    _, llm = make(tmp_path, [GOOD])
    llm.ask(
        Diagnosis,
        [{"role": "user", "content": "поставь диагноз"}],
        incident_id="inc_01", iteration=1, stage="diagnose", parts=PARTS,
    )
    context = read_log(tmp_path)[0]["context_tokens"]
    # Все части на месте, как у эталона A: metrics.py берёт их по ключу без проверки.
    assert set(context) == {"rules", "log", "report", "schema", "code", "memory"}
    assert sum(context.values()) == 1200  # prompt_tokens из FAKE_STATS
    assert context["code"] > context["log"] > context["rules"]
    assert context["memory"] == 0


def test_context_tokens_absent_without_parts(tmp_path):
    _, llm = make(tmp_path, [GOOD])
    ask(llm)
    assert read_log(tmp_path)[0]["context_tokens"] is None


def test_schema_can_be_sent_as_format(tmp_path):
    chat, llm = make(tmp_path, [GOOD], use_schema=True)
    ask(llm)
    assert chat.schemas[0]["title"] == "Diagnosis"


def test_cache_skips_model(tmp_path):
    chat, llm = make(tmp_path, [GOOD], cache=True)
    ask(llm)
    diagnosis, meta = ask(llm)
    assert isinstance(diagnosis, Diagnosis)
    assert meta["from_cache"] is True and len(chat.calls) == 1
    cached_line = read_log(tmp_path)[1]
    # Из кэша числа не пишем: они были бы выдуманными.
    assert cached_line["prompt_tokens"] is None and cached_line["e2e_ms"] is None
    assert read_log(tmp_path)[1]["from_cache"] is True


def test_can_think_detects_reasoning_model(monkeypatch):
    import sys
    import types

    fake = types.SimpleNamespace(
        show=lambda model: types.SimpleNamespace(capabilities=["completion", "thinking"])
    )
    monkeypatch.setitem(sys.modules, "ollama", fake)
    can_think.cache_clear()
    assert can_think("qwen4:32b") is True
    can_think.cache_clear()


def test_can_think_is_false_for_coder_model(monkeypatch):
    import sys
    import types

    fake = types.SimpleNamespace(show=lambda model: types.SimpleNamespace(capabilities=["completion"]))
    monkeypatch.setitem(sys.modules, "ollama", fake)
    can_think.cache_clear()
    assert can_think("qwen2.5-coder:3b") is False
    can_think.cache_clear()

def test_long_rationale_is_trimmed_not_rejected(tmp_path):
    long_patch = json.dumps({
        "edits": [{"file": "pipeline/stg_items.py", "search": "a", "replace": "b"}],
        "rationale": "очень длинное пояснение " * 30,
    })
    chat, llm = make(tmp_path, [long_patch])
    from pipeline_repair.agent.schemas import Patch

    patch, meta = llm.ask(
        Patch, [{"role": "user", "content": "почини"}],
        incident_id="inc_01", iteration=1, stage="fix",
    )
    assert patch is not None and len(chat.calls) == 1
    assert len(patch.rationale) == 300
    assert meta["valid_json"] is True


def test_looped_answer_is_bad_answer_not_crash(monkeypatch):
    import sys
    import types

    from pipeline_repair.agent import llm

    class ResponseError(Exception):
        pass

    def chat(self, **kwargs):
        yield {"message": {"content": '{"a": "x x x'}}
        raise ResponseError("prediction aborted, token repeat limit reached")

    client = type("Client", (), {"__init__": lambda self, timeout: None, "chat": chat})
    fake = types.SimpleNamespace(Client=client, ResponseError=ResponseError)
    monkeypatch.setitem(sys.modules, "ollama", fake)
    monkeypatch.setattr(llm, "can_think", lambda model: False)
    text, stats, ttft = llm.ollama_chat("m", [], 8192, 700)
    assert text == '{"a": "x x x' and ttft is not None
    assert stats["done_reason"] == "repeat"
