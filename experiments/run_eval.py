"""Прогнать агента на поломках и проверить его патчи по скрытым хешам.

    python experiments/run_eval.py --model qwen2.5-coder:3b --run-id trial_3b
    python experiments/run_eval.py --model qwen2.5-coder:3b --run-id trial_3b --incidents inc_01 inc_06

Без --incidents берутся все dev-поломки, --incidents test берёт все тестовые.
После прогона логи и отчёт появляются в experiments/<имя>. Имя задаёт --experiment, без него это
run-id. Проба на отдельных поломках попадает туда, только если --experiment задан. Прогоны с одним --experiment попадают в общий отчёт и сравниваются. Прогоны на тестовых
поломках лежат отдельно, в подпапке test, которая закрыта от git.
Если Ollama на другом компьютере (OLLAMA_HOST), видеокарту узнаём через --gpu-ssh:
    --gpu-ssh "-p <порт> root@<адрес>"
Другой агент подключается через --agent: в модуле нужны функция solve(incident, run_dir, model),
которая пишет логи по docs/METRICS_LOG.md, и число NUM_CTX.
Если прогон прервался, та же команда продолжит с места остановки.
"""

import argparse
import importlib
import json
import shutil
import sys
import tempfile
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import yaml

from chaos.checks import run_checks
from experiments.metrics import check_room, save_experiment
from oracle.check import matches_reference
from pipeline_repair.agent.hardware import warm_up
from pipeline_repair.agent.schemas import Edit
from pipeline_repair.profiler.stats import RESULT_TABLES
from pipeline_repair.sandbox.edits import change_code


def choose_incidents(names: list[str]) -> list[str]:
    for word, file in (("dev", "catalog.yaml"), ("test", "catalog_test.yaml")):
        if names == [word]:
            entries = yaml.safe_load((ROOT / "chaos" / file).read_text(encoding="utf-8"))
            return [entry["id"] for entry in entries]
    return names


def read_lines(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def write_lines(path: Path, records: list[dict]) -> None:
    lines = [json.dumps(record, ensure_ascii=False) + "\n" for record in records]
    path.write_text("".join(lines), encoding="utf-8")


def keep_finished(run_dir: Path) -> set[str]:
    """Оставить в логах только законченные поломки, чтобы при продолжении не было дублей."""
    scored = {record["incident_id"] for record in read_lines(run_dir / "scores.jsonl")}
    finished = {
        record["incident_id"]
        for record in read_lines(run_dir / "incidents.jsonl")
        if record["outcome"] != "error" and record["incident_id"] in scored
    }
    for name in ("llm_calls.jsonl", "incidents.jsonl", "scores.jsonl"):
        records = read_lines(run_dir / name)
        write_lines(run_dir / name, [r for r in records if r["incident_id"] in finished])
    return finished


def is_correct(incident: Path, patch: dict) -> bool:
    """Скрытая проверка: после патча таблицы полностью совпали с эталоном."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        code = Path(tmp) / "code"
        shutil.copytree(incident / "broken", code)
        change_code(code, [Edit(**edit) for edit in patch["edits"]])
        work = Path(tmp) / "work"
        run_checks(code, incident / "data", work, RESULT_TABLES)
        return matches_reference(work / "out")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--agent", default="pipeline_repair.agent.simple")
    parser.add_argument("--model", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--incidents", nargs="+", default=["dev"])
    parser.add_argument("--experiment", help="папка в experiments/ для отчёта")
    parser.add_argument("--gpu-ssh", help="параметры ssh для сервера, где работает Ollama")
    args = parser.parse_args()

    agent = importlib.import_module(args.agent)
    ids = choose_incidents(args.incidents)
    folder = ROOT / "chaos" / "incidents"
    absent = [name for name in ids if not (folder / name / "report.json").exists()]
    if absent:
        sys.exit(f"Сначала соберите поломки: python chaos/generate.py {' '.join(absent)}")

    run_dir = ROOT / "runs" / args.run_id
    experiment = args.experiment
    if experiment is None and args.incidents in (["dev"], ["test"]):
        experiment = args.run_id
    if experiment:
        earlier = {record["incident_id"] for record in read_lines(run_dir / "incidents.jsonl")}
        check_room(experiment, args.run_id, earlier | set(ids))
    run_dir.mkdir(parents=True, exist_ok=True)
    finished = keep_finished(run_dir)

    hardware = warm_up(args.model, agent.NUM_CTX, args.gpu_ssh)
    (run_dir / "hardware.json").write_text(json.dumps(hardware, indent=2), encoding="utf-8")

    for number, name in enumerate(ids, 1):
        if name in finished:
            print(f"[{number}/{len(ids)}] {name}: уже готова", flush=True)
            continue
        try:
            agent.solve(folder / name, run_dir, args.model)
        except Exception as error:  # noqa: BLE001
            # Одна упавшая поломка не должна остановить ночной прогон.
            traceback.print_exc()
            record = {
                "run_id": args.run_id,
                "incident_id": name,
                "model": args.model,
                "outcome": "error",
                "error": repr(error),
            }
            write_lines(
                run_dir / "incidents.jsonl", [*read_lines(run_dir / "incidents.jsonl"), record]
            )
        result = read_lines(run_dir / "incidents.jsonl")[-1]
        # Хеши сверяем, только если агент заявил, что починил.
        correct = (
            is_correct(folder / name, result["patch"]) if result["outcome"] == "fixed" else None
        )
        scores = read_lines(run_dir / "scores.jsonl")
        write_lines(run_dir / "scores.jsonl", [*scores, {"incident_id": name, "correct": correct}])
        print(
            f"[{number}/{len(ids)}] {name}: {result['outcome']}, верно: {correct}, "
            f"{result.get('e2e_ms', 0) / 1000:.0f} с",
            flush=True,
        )

    if experiment:
        saved = save_experiment([args.run_id], experiment)
        print(f"Отчёт: {saved / 'metrics.md'}")


if __name__ == "__main__":
    main()
