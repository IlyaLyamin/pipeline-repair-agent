"""Собрать инциденты из каталога и проверить, что каждый годен.

    python chaos/generate.py                все поломки
    python chaos/generate.py inc_01 inc_06  только перечисленные

chaos/catalog.yaml        dev-поломки, лежат в репозитории
chaos/catalog_test.yaml   test-поломки, только у участника A (в .gitignore)

Папка chaos/incidents/<id>/ содержит только то, что можно видеть агенту:
broken/ (сломанный пайплайн), data/ (изменённые CSV), run.log и report.json.
"""

import json
import shutil
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import yaml

from agent.schemas import Edit, Patch
from chaos.operators import change_code, change_data
from oracle.hashing import hash_run
from profiler.stats import RESULT_TABLES
from sandbox.runner import RAW, run_checks


def load_catalog() -> list[dict]:
    entries = []
    for name in ("catalog.yaml", "catalog_test.yaml"):
        path = ROOT / "chaos" / name
        if path.exists():
            entries += yaml.safe_load(path.read_text(encoding="utf-8"))
    return entries


def reference_patch(entry: dict) -> Patch | None:
    """Правильное исправление. None, если поломка неисправима."""
    if entry["class"] == "unrecoverable":
        return None
    if "fix" in entry:
        return Patch(edits=entry["fix"])
    # Поломка в коде: исправление это та же замена в обратную сторону.
    return Patch(
        edits=[{**e, "search": e["replace"], "replace": e["search"]} for e in entry["code"]]
    )


def matches_reference(out: Path) -> bool:
    """Скрытая проверка: таблицы результата совпали с эталонными."""
    reference = json.loads((ROOT / "oracle" / "reference_hashes.json").read_text(encoding="utf-8"))
    hashes = hash_run(out)
    return all(hashes.get(table) == reference[table] for table in RESULT_TABLES)


def build(entry: dict) -> tuple[bool, str]:
    """Создать папку инцидента и проверить поломку и эталонный патч."""
    incident = ROOT / "chaos" / "incidents" / entry["id"]
    shutil.rmtree(incident, ignore_errors=True)
    broken = incident / "broken"
    shutil.copytree(ROOT / "target", broken, ignore=shutil.ignore_patterns("__pycache__"))
    data = incident / "data"
    if "data" in entry:
        name = entry["data"]["file"]
        change_data(RAW / name, data / name, entry["data"]["sql"])
    else:
        change_code(broken, [Edit(**edit) for edit in entry["code"]])

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        work = Path(tmp) / "broken"
        report, log = run_checks(broken, data, work)
        (incident / "run.log").write_text(log, encoding="utf-8")
        (incident / "report.json").write_text(report.model_dump_json(indent=2), encoding="utf-8")
        changes_result = not matches_reference(work / "out")

        patch = reference_patch(entry)
        solved = False
        if patch:
            fixed = Path(tmp) / "fixed"
            shutil.copytree(broken, fixed)
            change_code(fixed, patch.edits)
            work = Path(tmp) / "fixed_work"
            fixed_report, _ = run_checks(fixed, data, work, RESULT_TABLES)
            solved = fixed_report.visible_pass and matches_reference(work / "out")

    if not changes_result:
        ok, verdict = False, "ПОЛОМКА НЕ МЕНЯЕТ РЕЗУЛЬТАТ"
    elif patch is None:
        ok, verdict = True, "неисправима, патча нет"
    elif solved:
        ok, verdict = True, "эталонный патч работает"
    else:
        ok, verdict = False, "ЭТАЛОННЫЙ ПАТЧ НЕ РАБОТАЕТ"
    seen = report.failed_stage or "ничего"
    return ok, f"{entry['id']}  {entry['class']:<14} заметно на: {seen:<7} {verdict}"


def main() -> None:
    wanted = set(sys.argv[1:])
    entries = [e for e in load_catalog() if not wanted or e["id"] in wanted]
    unknown = wanted - {e["id"] for e in entries}
    if unknown or not entries:
        sys.exit(f"Нет в каталоге: {', '.join(sorted(unknown)) or 'каталог пуст'}")

    results = []
    with ProcessPoolExecutor(max_workers=4) as pool:
        for ok, line in pool.map(build, entries):
            print(line, flush=True)
            results.append(ok)
    print(f"Годных поломок: {sum(results)} из {len(results)}")
    if not all(results):
        sys.exit(1)


if __name__ == "__main__":
    main()
