"""Отдельный процесс, в котором работает агент: python -m pipeline_repair.app.worker <папка починки> <модель>

Отдельный, чтобы его можно было остановить и чтобы адрес Ollama (OLLAMA_HOST) был у каждого
запуска свой. Агент любой: нужны solve(incident, run_dir, model) и NUM_CTX. Если solve умеет
on_event, приложение показывает его шаги по мере работы, иначе только итог.
"""

import importlib
import inspect
import json
import os
import sys
import time
from pathlib import Path

from pipeline_repair.agent.hardware import warm_up


def main() -> None:
    folder, model = Path(sys.argv[1]), sys.argv[2]
    agent = importlib.import_module(os.environ.get("PIPELINE_AGENT", "pipeline_repair.agent.orchestrator"))
    logs = folder / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    events = folder / "events.jsonl"

    def write(kind: str, **data: object) -> None:
        with open(events, "a", encoding="utf-8") as file:
            record = {"kind": kind, "time": time.time(), **data}
            file.write(json.dumps(record, ensure_ascii=False) + "\n")

    write("loading")
    start = time.perf_counter()
    hardware = warm_up(model, agent.NUM_CTX, None)
    hardware["warm_up_ms"] = round((time.perf_counter() - start) * 1000)
    (logs / "hardware.json").write_text(json.dumps(hardware), encoding="utf-8")
    write("loaded")
    extra = {"on_event": write} if "on_event" in inspect.signature(agent.solve).parameters else {}
    agent.solve(folder / "incident", logs, model, **extra)


if __name__ == "__main__":
    main()
