"""Показать полный цикл агента без Ollama и без CSV Olist.

    python scripts/agent_demo.py

Создаёт синтетическую поломку в runs/demo, отвечает заранее заготовленными
JSON вместо модели и проверяет патч по-настоящему: правила путей, применение
правок и наличие правильной колонки в результате. Запуск пайплайна и pytest
пропускаются, поэтому demo занимает секунды.
"""

import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pipeline_repair.agent.fake_llm import FakeChat
from pipeline_repair.agent.llm import JsonLLM
from pipeline_repair.agent.orchestrator import solve
from pipeline_repair.agent.schemas import VerifierReport

try:
    from pipeline_repair.sandbox.edits import change_code
    from pipeline_repair.sandbox.policy import find_violations
except ModuleNotFoundError as error:  # демо проверяет патч настоящими средствами A
    sys.exit(f"Для demo нужен duckdb: python -m pip install -r requirements.txt ({error})")

BROKEN = '''"""Шаг 3: очищенные позиции."""

import duckdb


def run(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("""
        CREATE OR REPLACE TABLE stg_items AS
        SELECT order_id, CAST(price AS DECIMAL(10, 2)) AS price FROM raw_items
    """)
'''

DIAGNOSIS = {
    "category": "schema_drift",
    "file": "pipeline/stg_items.py",
    "line_start": 10,
    "line_end": 10,
    "root_cause": "колонку price переименовали в price_brl",
    "confidence": 0.8,
    "recoverable": True,
}
WRONG_PATCH = {
    "edits": [{"file": "pipeline/stg_items.py", "search": "CAST(price_brl AS", "replace": "x"}],
    "rationale": "правлю фрагмент, которого нет",
}
RIGHT_PATCH = {
    "edits": [{"file": "pipeline/stg_items.py", "search": "CAST(price AS", "replace": "CAST(price_brl AS"}],
    "rationale": "в источнике новое имя колонки",
}


def build_incident(folder: Path) -> Path:
    """Папка поломки в том же виде, что даёт chaos/generate.py."""
    if folder.exists():
        shutil.rmtree(folder)
    pipeline = folder / "broken" / "pipeline"
    pipeline.mkdir(parents=True)
    (pipeline / "stg_items.py").write_text(BROKEN, encoding="utf-8")
    (pipeline / "stg_orders.py").write_text(
        'import duckdb\n\n\ndef run(con: duckdb.DuckDBPyConnection) -> None:\n'
        '    con.execute("CREATE OR REPLACE TABLE stg_orders AS SELECT order_id FROM raw_orders")\n',
        encoding="utf-8",
    )
    (folder / "run.log").write_text(
        'Traceback (most recent call last):\n  File "pipeline/stg_items.py", line 8, in run\n'
        "_duckdb.BinderException: Referenced column \"price\" not found\n",
        encoding="utf-8",
    )
    (folder / "report.json").write_text(
        json.dumps(
            {
                "visible_pass": False,
                "failed_stage": "run",
                "error_excerpt": 'Binder Error: Referenced column "price" not found',
                "anomalies": [],
                "policy_violations": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return folder


def checker(incident: Path, patch) -> VerifierReport:
    """Проверка без запуска пайплайна: правила путей, применение правок, имя колонки."""
    broken = incident / "broken"
    violations = find_violations(patch, broken)
    if violations:
        return VerifierReport(visible_pass=False, failed_stage="policy", policy_violations=violations)
    with tempfile.TemporaryDirectory() as tmp:
        code = Path(tmp) / "code"
        shutil.copytree(broken, code)
        try:
            change_code(code, patch.edits)
        except (ValueError, FileNotFoundError) as error:
            return VerifierReport(visible_pass=False, failed_stage="apply", error_excerpt=str(error))
        text = (code / "pipeline" / "stg_items.py").read_text(encoding="utf-8")
        ok = "CAST(price_brl AS" in text and "CAST(price AS" not in text
        return VerifierReport(
            visible_pass=ok,
            failed_stage=None if ok else "checks",
            error_excerpt="" if ok else "в запросе всё ещё старое имя колонки",
            stage_ms={"policy": 0.1, "apply": 0.2, "lint": 40.0},
        )


def main() -> None:
    run_dir = ROOT / "runs" / "demo"
    incident = build_incident(run_dir / "inc_99_broken")
    answers = [json.dumps(item, ensure_ascii=False) for item in (DIAGNOSIS, WRONG_PATCH, RIGHT_PATCH)]
    chat = FakeChat(answers)
    record = solve(
        incident,
        run_dir,
        "demo-model",
        llm=JsonLLM(run_dir, "demo", model="demo-model", chat=chat),
        verify_fn=checker,
    )
    print(json.dumps(record, ensure_ascii=False, indent=2))
    print()
    print(f"Логи прогона:     {run_dir / 'llm_calls.jsonl'}")
    print(f"Итог по поломке:  {run_dir / 'incidents.jsonl'}")
    print(f"Что видели модели: {run_dir / 'dialogs' / (incident.name + '.md')}")
    print(f"Ответов модели в заготовке: {len(chat.calls)} вызовов")


if __name__ == "__main__":
    main()
