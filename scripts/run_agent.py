"""Запуск агента руками, без experiments/run_eval.py.

    python scripts/run_agent.py --incidents inc_01 --run-id trial_7b --model qwen2.5-coder:3b
    python scripts/run_agent.py --incidents inc_01 inc_06 --run-id trial_7b

Скрытые хеши здесь не проверяются: для честной оценки нужен run_eval.py.
"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipeline_repair.agent.llm import MODEL
from pipeline_repair.agent.orchestrator import solve


def incident_dir(name: str) -> Path:
    """Имя поломки -> папка; готовый путь отдаём как есть."""
    path = Path(name)
    return path if path.is_dir() else ROOT / "chaos" / "incidents" / name


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--incidents", nargs="+", default=["inc_01"], help="имена поломок")
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--model", default=MODEL)
    args = parser.parse_args()

    run_dir = ROOT / "runs" / args.run_id
    for name in args.incidents:
        folder = incident_dir(name)
        if not (folder / "run.log").exists():
            print(f"{name}: нет папки {folder}. Сначала python chaos/generate.py {name}")
            continue
        record = solve(folder, run_dir, args.model)
        print(
            f"{record['incident_id']}: {record['outcome']}, попыток {record['iterations']}, "
            f"повторов {record['repeats']}, категория {record['category']}, "
            f"{record['e2e_ms'] / 1000:.0f} с"
        )
    print(f"Логи: {run_dir}")


if __name__ == "__main__":
    main()
