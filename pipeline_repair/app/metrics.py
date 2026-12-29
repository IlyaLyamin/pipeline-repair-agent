"""Подробная статистика: по починкам в приложении и по экспериментам из experiments/.

В приложении правильный ответ неизвестен, поэтому вместо «верно починено» показываем решения
человека. Доли верных и ложных починок есть только в экспериментах, где они сверены по хешам.
"""

import json
import math
from pathlib import Path
from statistics import mean

from pipeline_repair.app import storage

EXPERIMENTS = storage.ROOT / "experiments"
PARTS = ("rules", "log", "report", "schema", "code", "memory")
STAGES = ("policy", "apply", "lint", "prepare", "run", "tests", "checks")


def percentile(values: list[float], share: float) -> float | None:
    """Как np.percentile: между соседними значениями идём по прямой."""
    if not values:
        return None
    ordered = sorted(values)
    place = (len(ordered) - 1) * share / 100
    low = math.floor(place)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (place - low)


def spread(values: list[float]) -> dict:
    return {"p50": percentile(values, 50), "p95": percentile(values, 95), "values": values}


def summarize(calls: list[dict], incidents: list[dict], hardware: dict | None) -> dict:
    """Числа по логам агента. Поля и формулы те же, что в experiments/metrics.py."""
    done = [c for c in calls if c.get("error") is None and not c.get("from_cache")]
    finished = [i for i in incidents if i["outcome"] != "error"]
    ms = {id(c): sum(c[k] or 0 for k in ("load_ms", "prompt_eval_ms", "eval_ms")) for c in done}
    waits = [max(0.0, c["e2e_ms"] - ms[id(c)]) for c in done]
    total, verify = sum(i["e2e_ms"] for i in finished), sum(i["verify_ms"] for i in finished)
    model = sum(c["e2e_ms"] for c in done)
    counted = [c for c in done if c.get("context_tokens")]
    context = {part: mean(c["context_tokens"][part] for c in counted) for part in PARTS} | {
        "output": mean(c["output_tokens"] for c in counted),
        "free": mean(c["num_ctx"] - c["prompt_tokens"] - c["output_tokens"] for c in counted),
    } if counted else None
    stages: dict[str, list[float]] = {}
    for incident in finished:
        for one in incident.get("stage_ms") or []:
            for stage, value in one.items():
                stages.setdefault(stage, []).append(value)
    return {
        "calls": len(done),
        "attempts": mean(i["iterations"] for i in finished) if finished else None,
        "repeats": sum(i.get("repeats") or 0 for i in finished),
        "ttft": spread([c["ttft_ms"] / 1000 for c in done if c["ttft_ms"] is not None]),
        "tpot": spread([c["eval_ms"] / c["output_tokens"] for c in done if c["output_tokens"]]),
        "call": spread([c["e2e_ms"] / 1000 for c in done]),
        "wait": spread([w / 1000 for w in waits]),
        "total": spread([i["e2e_ms"] / 1000 for i in finished]),
        "tokens_in": sum(c["prompt_tokens"] for c in done),
        "tokens_out": sum(c["output_tokens"] for c in done),
        "invalid": sum(not c["valid_json"] for c in done),
        "context": context,
        "num_ctx": done[0]["num_ctx"] if done else None,
        "context_max": max(
            ((c["prompt_tokens"] + c["output_tokens"]) / c["num_ctx"] for c in done), default=None
        ),
        "shares": {
            "model": (model - sum(waits)) / total,
            "wait": sum(waits) / total,
            "verify": verify / total,
            "other": max(0.0, 1 - (model + verify) / total),
        }
        if total
        else None,
        "stages": {stage: mean(stages[stage]) for stage in STAGES if stage in stages},
        "hardware": hardware,
    }


def of_repair(repair: dict) -> dict | None:
    """Статистика одной починки для страницы запуска."""
    if not repair.get("calls"):
        return None
    records = [repair["result"]] if repair.get("result") else []
    return summarize(repair["calls"], records, repair.get("hardware"))


def of_app(only: str | None = None) -> dict:
    """Все починки в приложении, сгруппированные по модели."""
    groups: dict[str, dict] = {}
    runs = {"total": 0, "ok": 0, "failed": 0, "anomaly": 0}
    for pid in [only] if only else storage.list_pipelines():
        for rid in storage.list_runs(pid):
            run = storage.load_run(pid, rid)
            if run["status"] in runs:
                runs["total"] += 1
                runs[run["status"]] += 1
            for folder in sorted((storage.run_dir(pid, rid) / "repairs").glob("*/logs")):
                calls = storage.read_lines(folder / "llm_calls.jsonl")
                records = storage.read_lines(folder / "incidents.jsonl")
                if not calls:
                    continue
                group = groups.setdefault(
                    calls[0]["model"],
                    {"calls": [], "incidents": [], "hardware": None, "outcomes": {}},
                )
                group["calls"] += calls
                group["incidents"] += records
                hardware = folder / "hardware.json"
                if hardware.exists():
                    group["hardware"] = json.loads(hardware.read_text(encoding="utf-8"))
                last = run["repair"] or {}
                if str(last.get("number")) == folder.parent.name:
                    outcome = last["status"]
                else:
                    # После этой починки запускали ещё одну, итог берём из её собственного лога.
                    outcome = records[-1]["outcome"] if records else "cancelled"
                    outcome = {"fixed": "rejected"}.get(outcome, outcome)
                group["outcomes"][outcome] = group["outcomes"].get(outcome, 0) + 1
    models = [
        {
            "name": name,
            "repairs": sum(group["outcomes"].values()),
            "outcomes": group["outcomes"],
            **summarize(group["calls"], group["incidents"], group["hardware"]),
        }
        for name, group in groups.items()
    ]
    return {"runs": runs, "models": models}


def list_experiments() -> list[dict]:
    """Папки experiments/<имя>, где есть логи прогонов. Тестовые поломки идут отдельной строкой."""
    found = []
    for folder in sorted(EXPERIMENTS.glob("[0-9]*"), reverse=True):
        for place, kind in ((folder, "dev"), (folder / "test", "test")):
            if usable(place):
                found.append({"name": folder.name, "set": kind, "runs": len(usable(place))})
    return found


def usable(place: Path) -> list[Path]:
    return [
        path.parent
        for path in sorted(place.glob("*/incidents.jsonl"))
        if (path.parent / "scores.jsonl").exists() and (path.parent / "hardware.json").exists()
    ]


def of_experiment(name: str, kind: str) -> dict:
    """Те же числа и таблицы, что в отчёте эксперимента, в виде для страницы."""
    match = [e for e in list_experiments() if (e["name"], e["set"]) == (name, kind)]
    if not match:
        raise storage.NotFound(name)
    # Импорт здесь: matplotlib грузится пару секунд и нужен только этой странице.
    from chaos.generate import load_catalog
    from experiments import metrics

    place = EXPERIMENTS / name / ("test" if kind == "test" else "")
    catalog = {entry["id"]: entry for entry in load_catalog()}
    folders = usable(place)
    runs = [metrics.load_run(folder, catalog) for folder in folders]
    names = [run["name"] for run in runs]
    for run, folder in zip(runs, folders, strict=True):
        if names.count(run["name"]) > 1:
            run["name"] = folder.name
    ids = sorted({one for run in runs for one in run["verdicts"]})
    result = {
        "name": name,
        "set": kind,
        "models": [],
        "incidents": [
            {
                "id": one,
                "title": catalog[one]["title"].split(":")[0],
                "class": catalog[one]["class"],
                "verdicts": [run["verdicts"].get(one) for run in runs],
            }
            for one in ids
        ],
        "tables": [
            {"title": "Общие метрики", **parse(metrics.table(runs))},
            {"title": "По типам поломок", **parse(metrics.type_table(runs, catalog))},
            {"title": "На какой попытке починено верно", **parse(metrics.attempt_table(runs))},
            {"title": "Из чего состоит контекст", **parse(metrics.context_table(runs))},
        ],
        "test": metrics.mcnemar(*runs) if len(runs) == 2 else "",
    }
    for run, folder in zip(runs, folders, strict=True):
        numbers = summarize(
            storage.read_lines(folder / "llm_calls.jsonl"),
            storage.read_lines(folder / "incidents.jsonl"),
            json.loads((folder / "hardware.json").read_text(encoding="utf-8")),
        )
        result["models"].append(
            {
                "name": run["name"],
                "fix": [*run["fix"], *metrics.wilson(*run["fix"])],
                "far": [*run["far"], *metrics.wilson(*run["far"])],
                **numbers,
            }
        )
    return result


def parse(markdown: str) -> dict:
    """Таблица Markdown -> заголовок и строки."""
    rows = [[c.strip() for c in line.strip("|").split("|")] for line in markdown.splitlines()]
    return {"head": rows[0], "rows": rows[2:]}
