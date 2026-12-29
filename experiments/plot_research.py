"""Графики для docs/RESEARCH.md из логов тестовых прогонов.

    python experiments/plot_research.py

Читает experiments/04 и 08, пишет PNG в docs/images. Подписи на английском, как и сам отчёт.
"""

import json
from math import sqrt
from pathlib import Path
from statistics import median

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import yaml
from matplotlib.patches import FancyBboxPatch, Patch

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "images"
SIMPLE = ROOT / "experiments" / "04_flint_qwen4_full" / "test"
FULL = ROOT / "experiments" / "08_final_agent" / "test"
RUNS = [
    ("Simple agent\nQwen4 35B", SIMPLE / "qwen4_test"),
    ("Simple agent\nFlint 1.1", SIMPLE / "flint_test"),
    ("Full agent\nQwen4 35B", FULL / "final_b_test"),
    ("Full agent\nQwen2.5-Coder 7B", FULL / "final_b_7b_test"),
    ("Full agent\nQwen2.5-Coder 3B", FULL / "final_b_3b_test"),
]
ROWS = [5.2, 4.2, 2.7, 1.7, 0.7]  # высота строк: между двумя агентами просвет
NAMES = [name for name, _ in RUNS]

INK, SOFT, GRID = "#191919", "#666666", "#e6e6e6"
CORRECT, FALSE, HUMAN, LOST = "#257de0", "#f47230", "#b9c2ca", "#5f6b75"

TITLES = {
    "inc_02": "Purchase date column renamed",
    "inc_03": "Category column renamed in products file",
    "inc_04": "product_id renamed to sku",
    "inc_05": "Step outputs item_price, mart expects price",
    "inc_07": "Price with currency: R$ 58.90",
    "inc_08": "Dates as 02/10/2017 10:56:33",
    "inc_09": "Price in centavos: 5890",
    "inc_12": "Fallback to “unknown” category removed",
    "inc_13": "Empty category written as N/A",
    "inc_14": "12,000 extra orders with no ID or date",
    "inc_15": "10 categories listed twice",
    "inc_17": "6,000 duplicated products",
    "inc_18": "Extra join by order_id only",
    "inc_20": "Orders from June 2018 on cut off",
    "inc_21": "Purchase date replaced by delivery estimate",
    "inc_22": "Statuses in upper case: DELIVERED",
    "inc_24": "Counts orders instead of items",
    "inc_25": "Average price instead of sum",
    "inc_27": "Price missing in about 30% of items",
    "inc_28": "Products file has only a header",
    "inc_29": "Only 50,000 of 99,441 orders",
    "inc_30": "order_id encrypted in items",
}


def read_lines(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def load_run(folder: Path) -> dict[str, dict]:
    """По каждой поломке: итог correct, false или human, номер попытки и время."""
    correct = {s["incident_id"]: s["correct"] for s in read_lines(folder / "scores.jsonl")}
    result = {}
    for record in read_lines(folder / "incidents.jsonl"):
        name = record["incident_id"]
        fixed = "correct" if correct[name] else "false"
        result[name] = {
            "result": fixed if record["outcome"] == "fixed" else "human",
            "attempt": record["iterations"],
            "seconds": record["e2e_ms"] / 1000,
        }
    return result


def wilson(hits: int, total: int, z: float = 1.96) -> tuple[float, float]:
    share, scale = hits / total, 1 + z * z / total
    middle = share + z * z / 2 / total
    spread = z * sqrt(share * (1 - share) / total + z * z / 4 / total / total)
    return max(0.0, (middle - spread) / scale), min(1.0, (middle + spread) / scale)


def count(run: dict[str, dict], result: str) -> int:
    return sum(row["result"] == result for row in run.values())


def save(figure: plt.Figure, name: str) -> None:
    figure.savefig(OUT / name, dpi=160, bbox_inches="tight", pad_inches=0.2)
    plt.close(figure)


def plot_quality(runs: list[dict], fixable: int) -> None:
    figure, axes = plt.subplots(1, 2, figsize=(11, 4.1), sharey=True)
    figure.subplots_adjust(wspace=0.12)
    parts = [
        (f"Correct fixes, of {fixable} fixable breakages", "correct", CORRECT),
        ("False fixes, of all accepted fixes", "false", FALSE),
    ]
    for axis, (title, result, color) in zip(axes, parts, strict=True):
        for y, run in zip(ROWS, runs, strict=True):
            hits = count(run, result)
            total = fixable if result == "correct" else count(run, "correct") + hits
            if not total:
                axis.text(2, y, "no accepted fixes", va="center", color=SOFT)
                continue
            low, high = wilson(hits, total)
            share = 100 * hits / total
            axis.plot([100 * low, 100 * high], [y, y], color=color, lw=2)
            axis.plot(share, y, "o", ms=9, color=color, mec="white", mew=1.5)
            side = "center" if share > 12 else "left"
            axis.text(share, y + 0.24, f"{hits} of {total} ({share:.0f}%)", ha=side, fontsize=10.5)
        axis.set_title(title, pad=14)
        axis.set(xlim=(-2, 102), ylim=(0.2, 6))
        axis.set_xticks(range(0, 101, 25), [f"{x}%" for x in range(0, 101, 25)])
        axis.grid(axis="x", color=GRID)
    axes[0].set_yticks(ROWS, NAMES)
    note = "Dot: measured share. Line: 95% Wilson interval. Test set, one run per model."
    figure.text(0.125, -0.02, note, color=SOFT, fontsize=10)
    save(figure, "quality.png")


def plot_outcomes(runs: list[dict], lost: set[str]) -> None:
    figure, axis = plt.subplots(figsize=(10, 4))
    for y, run in zip(ROWS, runs, strict=True):
        handed = {name for name, row in run.items() if row["result"] == "human"}
        parts = [
            (count(run, "correct"), CORRECT, "white"),
            (count(run, "false"), FALSE, INK),
            (len(handed - lost), HUMAN, INK),
            (len(handed & lost), LOST, "white"),
        ]
        left = 0
        for size, color, ink in parts:
            if size:
                axis.barh(y, size, left=left, color=color, height=0.62, edgecolor="white", lw=2)
                middle = left + size / 2
                axis.text(middle, y, size, ha="center", va="center", color=ink, weight="bold")
            left += size
    axis.set_yticks(ROWS, NAMES)
    axis.set_xticks([])
    axis.set_xlim(0, len(runs[0]))
    axis.spines["bottom"].set_visible(False)
    labels = [
        (CORRECT, "Correct fix"),
        (FALSE, "False fix"),
        (HUMAN, "Fixable, handed to a human"),
        (LOST, "Unrecoverable, handed to a human"),
    ]
    axis.legend(
        handles=[Patch(color=color, label=label) for color, label in labels],
        ncol=4, frameon=False, loc="lower left", bbox_to_anchor=(-0.01, 1), fontsize=10,
        handlelength=1, columnspacing=1.4,
    )
    figure.suptitle(
        "What happened to the 22 test breakages",
        x=0.125, y=1.05, ha="left", weight="bold", fontsize=12.5,
    )
    save(figure, "outcomes.png")


def plot_incidents(runs: list[dict], classes: dict[str, str]) -> None:
    figure, axis = plt.subplots(figsize=(11, 9))
    y, previous = 0.0, ""
    for name, kind in classes.items():
        if kind != previous:
            axis.text(-4.75, y - 0.45, kind, weight="bold", fontsize=10.5, va="center")
            y, previous = y - 1.3, kind
        axis.text(-4.75, y, TITLES[name], va="center", fontsize=10.5)
        for x, run in enumerate(runs):
            row = run[name]
            expected = row["result"] == "human" and kind == "unrecoverable"
            color = {"correct": CORRECT, "false": FALSE}.get(
                row["result"], LOST if expected else HUMAN
            )
            text = {"correct": f"fixed · {row['attempt']}", "false": "false fix"}.get(
                row["result"], "to human"
            )
            style = "round,pad=0,rounding_size=.08"
            axis.add_patch(
                FancyBboxPatch((x - 0.44, y - 0.38), 0.88, 0.76, boxstyle=style, fc=color, ec="none")
            )
            ink = "white" if color in (CORRECT, LOST) else INK
            axis.text(x, y, text, ha="center", va="center", fontsize=9, color=ink)
        y -= 0.9
    for x, name in enumerate(NAMES):
        axis.text(x, 0.25, name.replace("-Coder", ""), ha="center", va="bottom", fontsize=9)
    axis.set(xlim=(-4.8, 4.5), ylim=(y + 0.3, 1.3))
    axis.axis("off")
    axis.set_title("Result for each test breakage (number: attempt that fixed it)", pad=12)
    save(figure, "incidents.png")


def plot_time(runs: list[dict]) -> None:
    figure, axis = plt.subplots(figsize=(10, 4))
    for y, run in zip(ROWS, runs, strict=True):
        seconds = [row["seconds"] for row in run.values()]
        middle = median(seconds)
        axis.scatter(seconds, [y] * len(seconds), s=55, color=CORRECT, alpha=0.35, lw=0)
        axis.plot([middle, middle], [y - 0.27, y + 0.27], color=INK, lw=2)
        axis.text(middle, y + 0.36, f"{middle:.1f} s", ha="center", fontsize=10.5)
    marks = (2, 5, 10, 20, 50, 100, 200)
    axis.set_xscale("log")
    axis.set_xticks(marks, [f"{x} s" for x in marks])
    axis.minorticks_off()
    axis.set(xlim=(1.6, 300), ylim=(0.2, 6))
    axis.set_yticks(ROWS, NAMES)
    axis.grid(axis="x", color=GRID)
    axis.set_title("Time per breakage", pad=12)
    note = (
        "Dot: one breakage. Black mark: median. Log scale. "
        "35B and Flint ran on an L40S server, 7B and 3B on a laptop."
    )
    figure.text(0.125, -0.03, note, color=SOFT, fontsize=10)
    save(figure, "time.png")


def main() -> None:
    plt.rcParams.update(
        {
            "font.family": ["Segoe UI", "DejaVu Sans"],
            "font.size": 11,
            "text.color": INK,
            "xtick.color": SOFT,
            "ytick.color": INK,
            "xtick.major.size": 0,
            "ytick.major.size": 0,
            "axes.edgecolor": GRID,
            "axes.axisbelow": True,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.spines.left": False,
            "axes.titleweight": "bold",
            "axes.titlesize": 12.5,
            "axes.titlelocation": "left",
        }
    )
    catalog = yaml.safe_load((ROOT / "chaos" / "catalog_test.yaml").read_text(encoding="utf-8"))
    classes = {entry["id"]: entry["class"] for entry in catalog}
    lost = {name for name, kind in classes.items() if kind == "unrecoverable"}
    runs = [load_run(folder) for _, folder in RUNS]
    OUT.mkdir(parents=True, exist_ok=True)
    plot_quality(runs, len(classes) - len(lost))
    plot_outcomes(runs, lost)
    plot_incidents(runs, classes)
    plot_time(runs)
    print(f"Готово: {OUT}")


if __name__ == "__main__":
    main()
