"""Посчитать метрики и построить графики по логам одного или нескольких прогонов.

    python experiments/metrics.py trial_3b trial_7b --out runs/trial_report

Прогоны берутся из папки runs/. В --out появятся metrics.md и графики PNG.
"""

import argparse
import json
import math
import sys
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from scipy.stats import binomtest

from chaos.generate import load_catalog

COLORS = ["#257de0", "#f47230", "#00b894"]
INK, MUTED, GRID = "#191919", "#666666", "#e4e4e4"
VERDICTS = {  # итог поломки: (цвет, знак в клетке)
    "верно": ("#008a17", "✓ верно"),
    "ложно": ("#ec4647", "✗ ложная починка"),
    "человеку": ("#e4e4e4", "→ человеку"),
    "сбой": ("#f2a600", "! сбой агента"),
}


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
            verdicts[name] = "человеку"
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
    return {
        "name": incidents[0]["model"],
        "verdicts": verdicts,
        "fix": (solved, len(fixable)),
        "far": (false, accepted),
        "lost": (sum(verdicts[n] == "человеку" for n in lost), len(lost)),
        "diagnosed": (diagnosed, len(finished)),
        "iterations": mean(i["iterations"] for i in finished),
        "ttft": [c["ttft_ms"] / 1000 for c in done if c["ttft_ms"] is not None],
        "tpot": [c["eval_ms"] / c["output_tokens"] for c in done if c["output_tokens"]],
        "call": [c["e2e_ms"] / 1000 for c in done],
        "incident": [i["e2e_ms"] / 1000 for i in finished],
        "input": [c["prompt_tokens"] for c in done],
        "output": [c["output_tokens"] for c in done],
        "context": max((c["prompt_tokens"] + c["output_tokens"]) / c["num_ctx"] for c in done),
        "invalid": (sum(not c["valid_json"] for c in done), len(done)),
        "shares": {
            "Модель": llm_ms / total_ms,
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
        return f"{low:.0%}–{high:.0%}" if pair[1] else "нет данных"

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
        ("TTFT, с: p50 / p95", lambda r: f"{p(r['ttft'], 50)} / {p(r['ttft'], 95)}"),
        (
            "TPOT, мс на токен: p50 / p95",
            lambda r: f"{p(r['tpot'], 50, 0)} / {p(r['tpot'], 95, 0)}",
        ),
        ("Запрос к модели, с: p50 / p95", lambda r: f"{p(r['call'], 50)} / {p(r['call'], 95)}"),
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
            ink = INK if verdict in ("человеку", "сбой") else "white"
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
    fig, ax = plt.subplots(figsize=(8, 0.9 + 0.65 * len(runs)))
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
    ax.legend(ncols=3, frameon=False, loc="upper center", bbox_to_anchor=(0.5, -0.18))
    save(fig, path)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("runs", nargs="+")
    parser.add_argument("--out", type=Path, default=ROOT / "runs" / "report")
    args = parser.parse_args()
    if len(args.runs) > len(COLORS):
        sys.exit(f"Не больше {len(COLORS)} прогонов на одном графике")

    catalog = {entry["id"]: entry for entry in load_catalog()}
    runs = [load_run(ROOT / "runs" / name, catalog) for name in args.runs]
    text = table(runs)
    if len(runs) == 2:
        text += "\n\n" + mcnemar(*runs)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "metrics.md").write_text(text + "\n", encoding="utf-8")
    plot_quality(runs, args.out / "quality.png")
    plot_incidents(runs, catalog, args.out / "incidents.png")
    plot_latency(runs, args.out / "latency.png")
    plot_time_shares(runs, args.out / "time_shares.png")
    print(text)


if __name__ == "__main__":
    main()
