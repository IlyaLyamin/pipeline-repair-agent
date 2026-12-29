"""Подмена Ollama для тестов: ответы выдаются по порядку, без модели и сети."""

FAKE_STATS = {
    "done_reason": "stop",
    "prompt_eval_count": 1200,
    "eval_count": 90,
    "load_duration": 40_000_000,
    "prompt_eval_duration": 1_900_000_000,
    "eval_duration": 3_000_000_000,
}


class FakeChat:
    """Заменяет ollama_chat: отдаёт заранее заданные ответы, запоминает запросы."""

    def __init__(self, answers: list[str], stats: dict | None = None) -> None:
        self.answers = list(answers)
        self.stats = stats or FAKE_STATS
        self.calls: list[list[dict]] = []
        self.schemas: list[dict | None] = []

    def __call__(self, model, messages, num_ctx, num_predict, schema=None):
        self.calls.append(messages)
        self.schemas.append(schema)
        text = self.answers.pop(0) if self.answers else "{}"
        return text, self.stats, 5.0
