"""Посчитать метрики и построить графики по логам одного или нескольких прогонов.

    python experiments/metrics.py trial_3b trial_7b --out runs/trial_report

Прогоны берутся из папки runs/. В --out появятся metrics.md и графики PNG.
С --experiment <имя> логи тоже копируются, и отчёт сравнивает все прогоны из этой папки:

    python experiments/metrics.py remote_32b remote_7b --experiment 03_remote_gpu
"""

import argparse
import json
import math
import shutil
import sys
from pathlib import Path
from statistics import mean, median

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import yaml
from scipy.stats import binomtest

from chaos.generate import load_catalog

COLORS = ["#257de0", "#f47230", "#00b894", "#f2a600"]
INK, MUTED, GRID = "#191919", "#666666", "#e4e4e4"
VERDICTS = {  # итог поломки: (цвет, знак в клетке)
    "верно": ("#008a17", "✓ верно"),
    "ложно": ("#ec4647", "✗ ложная починка"),
    "отказ": ("#e4e4e4", "→ модель отказалась"),
    "лимит": ("#bdbdbd", "→ кончились попытки"),
    "сбой": ("#f2a600", "! сбой агента"),
}
HANDED = ("отказ", "лимит")  # оба итога значат, что поломка ушла человеку
PARTS = {  # из чего состоит контекст: поле в логе -> (подпись, цвет)
    "rules": ("Инструкция", "#257de0"),
    "log": ("Лог ошибки", "#f47230"),
    "report": ("Отчёт проверки", "#00b894"),
    "schema": ("Сравнение схем", "#f2a600"),
    "code": ("Код", "#ee7fac"),
    "memory": ("Память", "#008a17"),
    "output": ("Ответ модели", "#6a4ce2"),
}
NO_DATA = "нет данных"


def dev_ids() -> set[str]:
    """Отладочные поломки. Остальные тестовые, их нельзя публиковать до конца эксперимента."""
    text = (ROOT / "chaos" / "catalog.yaml").read_text(encoding="utf-8")
    return {entry["id"] for entry in yaml.safe_load(text)}


def read_lines(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def wilson(successes: int, total: int, z: float = 1.96) -> tuple[float, float]:
    """95% интервал Уилсона: в каких пределах может быть настоящая доля при такой выборке."""
    if total == 0:
        return 0.0, 1.0
    p = successes / total
    center = (p + z * z / (2 * total)) / (1 + z * z / total)
    margin = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total**2)) / (1 + z * z / total)
    return max(0.0, center - margin), min(1.0, center + margin)


def server_ms(call: dict) -> float:
    """Сколько работал сам сервер: загрузка модели, чтение запроса и генерация."""
    return sum(call[key] or 0 for key in ("load_ms", "prompt_eval_ms", "eval_ms"))


def keep_useful(folders: list[Path]) -> list[Path]:
    """Убрать прогоны, где агент упал на всех поломках: считать по ним нечего."""
    useful = []
    for folder in folders:
        incidents = read_lines(folder / "incidents.jsonl")
        if any(i["outcome"] != "error" for i in incidents):
            useful.append(folder)
            continue
        reason = f" Последняя ошибка: {incidents[-1]['error']}." if incidents else ""
        print(f"Пропускаю {folder.name}: нет ни одной законченной поломки.{reason}")
    if not useful:
        sys.exit(
            "Отчёт не построен. Проверьте, что Ollama отвечает (и туннель открыт), "
            "и повторите прогон той же командой. Логи остались в runs/."
        )
    return useful


def load_run(run_dir: Path, catalog: dict[str, dict]) -> dict:
    """Прочитать логи прогона и посчитать по ним все числа."""
    incidents = read_lines(run_dir / "incidents.jsonl")
    correct = {s["incident_id"]: s["correct"] for s in read_lines(run_dir / "scores.jsonl")}
    calls = [c for c in read_lines(run_dir / "llm_calls.jsonl") if not c["from_cache"]]
    done = [c for c in calls if c["error"] is None]
    hardware = json.loads((run_dir / "hardware.json").read_text(encoding="utf-8"))

    verdicts = {}
    for i in incidents:
        name, outcome = i["incident_id"], i["outcome"]
        if outcome == "error":
            verdicts[name] = "сбой"
        elif outcome == "fixed":
            verdicts[name] = "верно" if correct[name] else "ложно"
        else:
            verdicts[name] = "отказ" if outcome == "escalated" else "лимит"
    fixable = [n for n in verdicts if catalog[n]["class"] != "unrecoverable"]
    lost = [n for n in verdicts if catalog[n]["class"] == "unrecoverable"]
    solved = sum(verdicts[n] == "верно" for n in fixable)
    accepted = sum(v in ("верно", "ложно") for v in verdicts.values())
    false = sum(v == "ложно" for v in verdicts.values())
    finished = [i for i in incidents if i["outcome"] != "error"]
    diagnosed = sum(i["category"] == catalog[i["incident_id"]]["class"] for i in finished)

    total_ms = sum(i["e2e_ms"] for i in finished)
    verify_ms = sum(i["verify_ms"] for i in finished)
    names = {i["incident_id"] for i in finished}
    llm_ms = sum(c["e2e_ms"] for c in done if c["incident_id"] in names)
    # Время запроса, которое Ollama не считает своей работой: сеть и её мелкие расходы.
    waits = {id(c): max(0.0, c["e2e_ms"] - server_ms(c)) for c in done}
    wait_ms = sum(waits[id(c)] for c in done if c["incident_id"] in names)
    # Поля repeats и context_tokens появились вместе с памятью, в старых логах их нет.
    counted = [c for c in done if c.get("context_tokens")]
    return {
        "name": incidents[0]["model"],
        "verdicts": verdicts,
        "finished": {i["incident_id"]: i for i in finished},
        "repeats": (
            sum(i["repeats"] for i in finished) if all("repeats" in i for i in finished) else None
        ),
        "parts": [
            {
                "iteration": c["iteration"],
                "free": c["num_ctx"] - c["prompt_tokens"] - c["output_tokens"],
                "num_ctx": c["num_ctx"],
                **c["context_tokens"],
                "output": c["output_tokens"],
            }
            for c in counted
        ],
        "fix": (solved, len(fixable)),
        "far": (false, accepted),
        "lost": (sum(verdicts[n] in HANDED for n in lost), len(lost)),
        "diagnosed": (diagnosed, len(finished)),
        "iterations": mean(i["iterations"] for i in finished),
        "ttft": [c["ttft_ms"] / 1000 for c in done if c["ttft_ms"] is not None],
        "tpot": [c["eval_ms"] / c["output_tokens"] for c in done if c["output_tokens"]],
        "call": [c["e2e_ms"] / 1000 for c in done],
        "wait": [waits[id(c)] / 1000 for c in done],
        "incident": [i["e2e_ms"] / 1000 for i in finished],
        "input": [c["prompt_tokens"] for c in done],
        "output": [c["output_tokens"] for c in done],
        "context": max((c["prompt_tokens"] + c["output_tokens"]) / c["num_ctx"] for c in done),
        "invalid": (sum(not c["valid_json"] for c in done), len(done)),
        "shares": {
            "Модель": (llm_ms - wait_ms) / total_ms,
            "Сеть и накладные": wait_ms / total_ms,
            "Проверка патча": verify_ms / total_ms,
            "Остальное": max(0.0, 1 - (llm_ms + verify_ms) / total_ms),
        },
        "memory": hardware["model_bytes"] / 1e9,
        "on_gpu": hardware["model_vram_bytes"] / hardware["model_bytes"],
    }


def table(runs: list[dict]) -> str:
    def share(pair: tuple[int, int]) -> str:
        return f"{pair[0]} из {pair[1]}" + (f" ({pair[0] / pair[1]:.0%})" if pair[1] else "")

    def interval(pair: tuple[int, int]) -> str:
        low, high = wilson(*pair)
        return f"{low:.0%}–{high:.0%}" if pair[1] else NO_DATA

    def p(values: list[float], q: int, digits: int = 1) -> str:
        return f"{np.percentile(values, q):.{digits}f}"

    rows = [
        ("Fix rate: верно починено из исправимых", lambda r: share(r["fix"])),
        ("Fix rate, 95% интервал", lambda r: interval(r["fix"])),
        ("FAR: ложные среди принятых починок", lambda r: share(r["far"])),
        ("FAR, 95% интервал", lambda r: interval(r["far"])),
        ("Неисправимые, переданы человеку", lambda r: share(r["lost"])),
        ("Класс поломки назван верно", lambda r: share(r["diagnosed"])),
        ("Попыток на поломку, среднее", lambda r: f"{r['iterations']:.1f}"),
        (
            "Повторов прошлого патча",
            lambda r: NO_DATA if r["repeats"] is None else str(r["repeats"]),
        ),
        ("TTFT, с: p50 / p95", lambda r: f"{p(r['ttft'], 50)} / {p(r['ttft'], 95)}"),
        (
            "TPOT, мс на токен: p50 / p95",
            lambda r: f"{p(r['tpot'], 50, 0)} / {p(r['tpot'], 95, 0)}",
        ),
        ("Запрос к модели, с: p50 / p95", lambda r: f"{p(r['call'], 50)} / {p(r['call'], 95)}"),
        (
            "Сеть и накладные расходы (в том числе Ollama) в запросе, с: p50 / p95",
            lambda r: f"{p(r['wait'], 50, 2)} / {p(r['wait'], 95, 2)}",
        ),
        (
            "Поломка целиком, с: p50 / максимум",
            lambda r: f"{p(r['incident'], 50)} / {max(r['incident']):.1f}",
        ),
        ("Запросов к модели", lambda r: str(len(r["call"]))),
        (
            "Токены на входе: всего / среднее",
            lambda r: f"{sum(r['input'])} / {mean(r['input']):.0f}",
        ),
        (
            "Токены на выходе: всего / среднее",
            lambda r: f"{sum(r['output'])} / {mean(r['output']):.0f}",
        ),
        ("Контекст занят, максимум", lambda r: f"{r['context']:.0%}"),
        ("Ответы не по формату", lambda r: share(r["invalid"])),
        *[
            (f"Доля времени: {part.lower()}", lambda r, part=part: f"{r['shares'][part]:.0%}")
            for part in runs[0]["shares"]
        ],
        ("Память модели, ГБ", lambda r: f"{r['memory']:.1f}"),
        ("Модель на видеокарте", lambda r: f"{r['on_gpu']:.0%}"),
    ]
    lines = ["| Метрика | " + " | ".join(r["name"] for r in runs) + " |"]
    lines.append("|---" * (len(runs) + 1) + "|")
    lines += [f"| {name} | " + " | ".join(get(r) for r in runs) + " |" for name, get in rows]
    return "\n".join(lines)


def type_rows(runs: list[dict], catalog: dict[str, dict]) -> list[tuple[str, dict, list[str]]]:
    """Тип поломки, прогон и его поломки этого типа. Порядок типов как в каталоге."""
    types = dict.fromkeys(entry["class"] for entry in catalog.values())
    return [
        (kind, run, names)
        for kind in types
        for run in runs
        if (names := [n for n in run["verdicts"] if catalog[n]["class"] == kind])
    ]


def type_table(runs: list[dict], catalog: dict[str, dict]) -> str:
    titles = ["Тип поломки", "Модель", "Поломок", "Верно", "Ложно", "Отказ"]
    titles += ["Кончились попытки", "Попыток, среднее", "Время, с, медиана"]
    lines = [
        "| " + " | ".join(titles) + " |",
        "|---" * len(titles) + "|",
    ]
    for kind, run, names in type_rows(runs, catalog):
        verdicts = [run["verdicts"][n] for n in names]
        counts = [str(verdicts.count(v)) for v in ("верно", "ложно", "отказ", "лимит")]
        records = [run["finished"][n] for n in names if n in run["finished"]]
        attempts = f"{mean(r['iterations'] for r in records):.1f}" if records else NO_DATA
        seconds = f"{median(r['e2e_ms'] for r in records) / 1000:.1f}" if records else NO_DATA
        cells = [kind, run["name"], str(len(names)), *counts, attempts, seconds]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def attempt_table(runs: list[dict]) -> str:
    """На какой попытке получилась верная починка."""
    last = max(i["iterations"] for r in runs for i in r["finished"].values())
    lines = [
        "| Модель | " + " | ".join(f"Попытка {k}" for k in range(1, last + 1)) + " |",
        "|---" * (last + 1) + "|",
    ]
    for run in runs:
        solved = [
            i["iterations"] for n, i in run["finished"].items() if run["verdicts"][n] == "верно"
        ]
        lines.append(
            f"| {run['name']} | "
            + " | ".join(str(solved.count(k)) for k in range(1, last + 1))
            + " |"
        )
    return "\n".join(lines)


def context_table(runs: list[dict]) -> str:
    """Среднее число токенов на запрос и доля от всего контекста."""
    lines = ["| Часть контекста | " + " | ".join(r["name"] for r in runs) + " |"]
    lines.append("|---" * (len(runs) + 1) + "|")
    for part, title in [*((k, v[0]) for k, v in PARTS.items()), ("free", "Свободно")]:
        cells = []
        for run in runs:
            tokens = [c[part] for c in run["parts"]]
            share = sum(tokens) / sum(c["num_ctx"] for c in run["parts"]) if tokens else 0
            cells.append(f"{mean(tokens):.0f} ({share:.1%})" if tokens else NO_DATA)
        lines.append(f"| {title} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def mcnemar(first: dict, second: dict) -> str:
    """Точный тест Макнемара: случайна ли разница между двумя прогонами на тех же поломках."""
    common = first["verdicts"].keys() & second["verdicts"].keys()
    pairs = [(first["verdicts"][n] == "верно", second["verdicts"][n] == "верно") for n in common]
    only_first = sum(a and not b for a, b in pairs)
    only_second = sum(b and not a for a, b in pairs)
    different = only_first + only_second
    p = binomtest(only_first, different).pvalue if different else 1.0
    return (
        f"Тест Макнемара: только {first['name']} починила {only_first}, "
        f"только {second['name']} починила {only_second}, p = {p:.2f}."
    )


def clean_axes(ax: plt.Axes, title: str) -> None:
    ax.set_title(title, loc="left", fontsize=11, color=INK, pad=10)
    ax.spines[["top", "right", "left"]].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.tick_params(length=0, colors=MUTED)
    ax.set_axisbelow(True)


def save(fig: plt.Figure, path: Path) -> None:
    fig.savefig(path, dpi=160, bbox_inches="tight", facecolor="white")
    plt.close(fig)


def plot_quality(runs: list[dict], path: Path) -> None:
    """Доли с 95% интервалами: на малой выборке интервал важнее самой доли."""
    fig, axes = plt.subplots(1, 2, figsize=(9, 3.6), sharey=True, layout="constrained")
    titles = ("Fix rate: верно починено из исправимых", "FAR: ложные среди принятых починок")
    for ax, key, title in zip(axes, ("fix", "far"), titles, strict=True):
        for x, run in enumerate(runs):
            done, total = run[key]
            if not total:
                ax.text(x, 0.03, "нет принятых", ha="center", color=MUTED)
                continue
            value = done / total
            low, high = wilson(done, total)
            # При 0% и 100% из-за округления граница может оказаться чуть по другую сторону доли.
            low, high = min(low, value), max(high, value)
            ax.bar(x, value, width=0.45, color=COLORS[x])
            ax.errorbar(
                x, value, yerr=[[value - low], [high - value]], color=INK, capsize=4, lw=1.2
            )
            ax.text(
                x + 0.27,
                min(max(value, 0.06), 0.97),
                f"{value:.0%}\n{done} из {total}",
                va="center",
                color=INK,
            )
        ax.set_xticks(range(len(runs)), [r["name"] for r in runs])
        ax.set_xlim(-0.5, len(runs) - 0.2)
        ax.set_ylim(0, 1.05)
        ax.yaxis.set_major_formatter(matplotlib.ticker.PercentFormatter(1))
        ax.grid(axis="y", color=GRID, lw=0.8)
        clean_axes(ax, title)
    save(fig, path)


def plot_incidents(runs: list[dict], catalog: dict[str, dict], path: Path) -> None:
    """Итог каждой поломки у каждой модели."""
    names = sorted({name for run in runs for name in run["verdicts"]})
    fig, ax = plt.subplots(figsize=(5 + 2.1 * len(runs), 0.8 + 0.42 * len(names)))
    for y, name in enumerate(names):
        for x, run in enumerate(runs):
            if name not in run["verdicts"]:
                continue
            verdict = run["verdicts"][name]
            color, label = VERDICTS[verdict]
            ax.barh(y, 0.96, left=x, height=0.88, color=color)
            ink = "white" if verdict in ("верно", "ложно") else INK
            ax.text(x + 0.48, y, label, ha="center", va="center", color=ink, fontsize=9)
    labels = []
    for name in names:
        title = catalog[name]["title"].split(":")[0]
        mark = " (неисправима)" if catalog[name]["class"] == "unrecoverable" else ""
        labels.append(f"{title}{mark}  {name}")
    ax.set_yticks(range(len(names)), labels)
    ax.set_xticks([x + 0.48 for x in range(len(runs))], [r["name"] for r in runs])
    ax.xaxis.tick_top()
    ax.invert_yaxis()
    ax.set_xlim(0, len(runs))
    ax.spines[:].set_visible(False)
    ax.tick_params(length=0, colors=INK)
    save(fig, path)


def plot_types(runs: list[dict], catalog: dict[str, dict], path: Path) -> None:
    """Итоги по типам поломок: одна клетка это одна поломка."""
    rows = type_rows(runs, catalog)
    types = list(dict.fromkeys(kind for kind, _, _ in rows))
    fig, axes = plt.subplots(
        1,
        len(runs),
        figsize=(2 + 4 * len(runs), 1.4 + 0.45 * len(types)),
        sharey=True,
        sharex=True,
        squeeze=False,
        layout="constrained",
    )
    for ax, run in zip(axes[0], runs, strict=True):
        for kind, other, names in rows:
            if other is not run:
                continue
            verdicts = sorted((run["verdicts"][n] for n in names), key=list(VERDICTS).index)
            for x, verdict in enumerate(verdicts):
                color, label = VERDICTS[verdict]
                ax.barh(types.index(kind), 0.96, left=x, height=0.8, color=color)
                ink = "white" if verdict in ("верно", "ложно") else INK
                ax.text(x + 0.48, types.index(kind), label[0], ha="center", va="center", color=ink)
        ax.set_yticks(range(len(types)), types)
        ax.set_xticks([])
        clean_axes(ax, run["name"])
        ax.spines[:].set_visible(False)
    axes[0][0].invert_yaxis()
    used = [v for v in VERDICTS if any(v in run["verdicts"].values() for run in runs)]
    handles = [plt.Rectangle((0, 0), 1, 1, color=VERDICTS[v][0]) for v in used]
    labels = [VERDICTS[v][1] for v in used]
    fig.legend(handles, labels, ncols=len(used), frameon=False, loc="outside lower center")
    save(fig, path)


def plot_context(runs: list[dict], path: Path) -> None:
    """Сколько токенов занимает каждая часть запроса и как растёт память от попытки к попытке."""
    fig, axes = plt.subplots(
        1,
        len(runs),
        figsize=(1.5 + 4.5 * len(runs), 4.6),
        sharey=True,
        squeeze=False,
        layout="constrained",
    )
    for ax, run in zip(axes[0], runs, strict=True):
        clean_axes(ax, run["name"])
        ax.grid(axis="y", color=GRID, lw=0.8)
        numbers = sorted({c["iteration"] for c in run["parts"]})
        if not numbers:
            ax.text(0.5, 0.5, NO_DATA, ha="center", transform=ax.transAxes, color=MUTED)
            continue
        bottom = np.zeros(len(numbers))
        for part, (_, color) in PARTS.items():
            values = np.array(
                [mean(c[part] for c in run["parts"] if c["iteration"] == k) for k in numbers]
            )
            ax.bar(numbers, values, 0.6, bottom=bottom, color=color, edgecolor="white", lw=1)
            bottom += values
        for number, total in zip(numbers, bottom, strict=True):
            ax.text(number, total + 25, f"{total:.0f}", ha="center", color=INK)
        counts = [sum(c["iteration"] == k for c in run["parts"]) for k in numbers]
        ax.set_xticks(numbers, [f"{k}\n(n={n})" for k, n in zip(numbers, counts, strict=True)])
        ax.set_xlabel("Номер попытки, n: сколько было запросов", color=MUTED)
    axes[0][0].set_ylabel("Токенов на запрос, оценка", color=MUTED)
    handles = [plt.Rectangle((0, 0), 1, 1, color=color) for _, color in PARTS.values()]
    labels = [title for title, _ in PARTS.values()]
    fig.legend(handles[::-1], labels[::-1], frameon=False, loc="outside right upper")
    save(fig, path)


def plot_latency(runs: list[dict], path: Path) -> None:
    """Каждая точка это один запрос или одна поломка, черта это медиана."""
    panels = (
        ("ttft", "До первого токена (TTFT), с"),
        ("call", "Один запрос к модели, с"),
        ("incident", "Поломка целиком, с"),
    )
    fig, axes = plt.subplots(1, 3, figsize=(11, 3.6), layout="constrained")
    rng = np.random.default_rng(0)
    for ax, (key, title) in zip(axes, panels, strict=True):
        for x, run in enumerate(runs):
            values = run[key]
            shift = rng.uniform(-0.1, 0.1, len(values))
            ax.scatter(x + shift, values, s=40, color=COLORS[x], edgecolor="white", lw=1)
            middle = np.median(values)
            ax.plot([x - 0.2, x + 0.2], [middle, middle], color=INK, lw=2)
            ax.text(x + 0.25, middle, f"{middle:.1f}", va="center", color=INK)
        ax.set_xticks(range(len(runs)), [r["name"] for r in runs])
        ax.set_xlim(-0.5, len(runs) - 0.3)
        ax.set_ylim(bottom=0)
        ax.grid(axis="y", color=GRID, lw=0.8)
        clean_axes(ax, title)
    save(fig, path)


def plot_time_shares(runs: list[dict], path: Path) -> None:
    fig, ax = plt.subplots(figsize=(9, 0.9 + 0.65 * len(runs)))
    for y, run in enumerate(runs):
        left = 0.0
        for color, (part, share) in zip(COLORS, run["shares"].items(), strict=True):
            ax.barh(
                y,
                share,
                left=left,
                height=0.5,
                color=color,
                edgecolor="white",
                lw=2,
                label=part if y == 0 else None,
            )
            if share >= 0.06:
                ink = "white" if color == COLORS[0] else INK
                ax.text(left + share / 2, y, f"{share:.0%}", ha="center", va="center", color=ink)
            left += share
    ax.set_yticks(range(len(runs)), [r["name"] for r in runs])
    ax.invert_yaxis()
    ax.set_xlim(0, 1)
    ax.xaxis.set_major_formatter(matplotlib.ticker.PercentFormatter(1))
    clean_axes(ax, "На что уходит время агента")
    ax.legend(ncols=4, frameon=False, loc="upper center", bbox_to_anchor=(0.5, -0.18))
    save(fig, path)


def write_report(folders: list[Path], out: Path) -> str:
    """Посчитать метрики по папкам с логами и сохранить таблицы и графики в out."""
    folders = keep_useful(folders)
    if len(folders) > len(COLORS):
        sys.exit(f"Не больше {len(COLORS)} прогонов на одном графике")
    catalog = {entry["id"]: entry for entry in load_catalog()}
    runs = [load_run(folder, catalog) for folder in folders]
    models = [run["name"] for run in runs]
    for run, folder in zip(runs, folders, strict=True):
        # Одна модель в двух прогонах: без имени прогона их не различить.
        if models.count(run["name"]) > 1:
            run["name"] = folder.name
    sections = [
        "# Общие метрики\n\n" + table(runs),
        "# По типам поломок\n\n" + type_table(runs, catalog),
        "# На какой попытке починено верно\n\n" + attempt_table(runs),
        "# Из чего состоит контекст\n\nСреднее число токенов на запрос, в скобках доля от всего "
        "контекста.\nКуски входа это оценка: общее число делится по длине текста. "
        "Ответ и свободное место точные.\n\n" + context_table(runs),
    ]
    if len(runs) == 2:
        sections[0] += "\n\n" + mcnemar(*runs)
    text = "\n\n".join(sections)
    out.mkdir(parents=True, exist_ok=True)
    (out / "metrics.md").write_text(text + "\n", encoding="utf-8")
    plot_quality(runs, out / "quality.png")
    plot_incidents(runs, catalog, out / "incidents.png")
    plot_types(runs, catalog, out / "types.png")
    plot_context(runs, out / "context.png")
    plot_latency(runs, out / "latency.png")
    plot_time_shares(runs, out / "time_shares.png")
    return text


def choose_place(name: str, ids: set[str]) -> Path:
    """Куда в experiments/<name> класть прогон. Всё, где есть тестовые поломки, идёт в test."""
    folder = ROOT / "experiments" / name
    return folder if ids <= dev_ids() else folder / "test"


def check_room(name: str, run_id: str, ids: set[str]) -> None:
    """Проверить до запуска модели, что прогон поместится в общий отчёт."""
    place = choose_place(name, ids)
    others = [p.parent.name for p in place.glob("*/incidents.jsonl") if p.parent.name != run_id]
    if len(others) >= len(COLORS):
        sys.exit(
            f"В {place} уже {len(others)} прогонов, больше в один отчёт не помещается. "
            "Задайте другое имя в --experiment."
        )


def hide_tests(folder: Path) -> None:
    """Закрыть подпапку test от git. Чужие строки в .gitignore сохраняем."""
    path = folder / ".gitignore"
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    # Строка с ! ниже могла бы снова открыть папку, поэтому правило должно стоять после неё.
    rules = [line for line in lines if line == "test/" or line.startswith("!")]
    if not rules or rules[-1] != "test/":
        path.write_text("\n".join([*lines, "test/"]) + "\n", encoding="utf-8")


def save_experiment(run_ids: list[str], name: str) -> Path:
    """Сложить прогоны в experiments/<name>, сделать отчёт и вернуть папку с ним.

    Прогоны с тестовыми поломками лежат в подпапке test со своим отчётом, git её не видит.
    """
    folder = ROOT / "experiments" / name
    sources = keep_useful([ROOT / "runs" / run_id for run_id in run_ids])
    folder.mkdir(parents=True, exist_ok=True)
    hide_tests(folder)
    changed = []
    for source in sources:
        ids = {record["incident_id"] for record in read_lines(source / "incidents.jsonl")}
        place = choose_place(name, ids)
        shutil.copytree(source, place / source.name, dirs_exist_ok=True)
        if place not in changed:
            changed.append(place)
    for place in changed:
        runs = sorted(path.parent for path in place.glob("*/incidents.jsonl"))
        write_report(runs, place / "report")
    readme = folder / "README.md"
    # Готовый README не трогаем: в нём могут быть выводы, написанные руками.
    if not readme.exists():
        readme.write_text(
            f"# {name}\n\nТаблицы и графики в `report`, логи прогонов в соседних папках.\n",
            encoding="utf-8",
        )
    return changed[-1] / "report"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("runs", nargs="+")
    parser.add_argument("--out", type=Path, default=ROOT / "runs" / "report")
    parser.add_argument("--experiment", help="сохранить логи и отчёт в experiments/<имя>")
    args = parser.parse_args()
    if args.experiment:
        report = save_experiment(args.runs, args.experiment)
        print((report / "metrics.md").read_text(encoding="utf-8"))
    else:
        print(write_report([ROOT / "runs" / name for name in args.runs], args.out))


if __name__ == "__main__":
    main()
