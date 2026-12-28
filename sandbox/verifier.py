"""Verifier: проверить патч агента на копии сломанного пайплайна.

    report = verify(Path("chaos/incidents/inc_01"), patch)

Этапы идут по порядку, на первой ошибке проверка останавливается:
policy, apply, lint, run, tests, checks. Последние три выполняет run_checks.
Эталонных хешей Verifier не знает: visible_pass значит только, что прошли видимые проверки.
В report.stage_ms лежит время пройденных этапов: policy, apply, lint, prepare (копирование
кода и CSV), run, tests, checks.
"""

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from agent.schemas import Patch, VerifierReport
from chaos.operators import change_code
from profiler.stats import RESULT_TABLES
from sandbox.policy import find_violations
from sandbox.runner import clean, run_checks, tail, timed

# Только настоящие ошибки: синтаксис и неизвестные имена. К стилю не придираемся.
LINT_RULES = "E9,F63,F7,F82"


def verify(incident: Path, patch: Patch) -> VerifierReport:
    """Применить патч к копии incident/broken и вернуть отчёт. Папка инцидента не меняется."""
    broken = incident / "broken"
    stage_ms: dict[str, float] = {}

    def fail(stage: str, **details: object) -> VerifierReport:
        return VerifierReport(visible_pass=False, failed_stage=stage, stage_ms=stage_ms, **details)

    with timed(stage_ms, "policy"):
        violations = find_violations(patch, broken)
    if violations:
        return fail("policy", policy_violations=violations)

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        patched = Path(tmp) / "patched"
        try:
            with timed(stage_ms, "apply"):
                shutil.copytree(broken, patched, ignore=shutil.ignore_patterns("__pycache__"))
                change_code(patched, patch.edits)
        except ValueError as error:
            return fail("apply", error_excerpt=str(error))

        with timed(stage_ms, "lint"):
            lint_errors = lint(patched)
        if lint_errors:
            return fail("lint", error_excerpt=lint_errors)

        # Сырые таблицы не сверяем: патч чинит код, а источник остаётся сломанным.
        report, _ = run_checks(patched, incident / "data", Path(tmp) / "work", RESULT_TABLES)
        report.stage_ms = {**stage_ms, **report.stage_ms}
        return report


def lint(code_dir: Path) -> str:
    """Проверить код через ruff, не запуская его. Пустая строка значит, что ошибок нет."""
    command = [sys.executable, "-m", "ruff", "check", "--isolated", "--no-cache"]
    result = subprocess.run(
        [*command, "--output-format", "concise", "--select", LINT_RULES, "pipeline"],
        cwd=code_dir,
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return "" if result.returncode == 0 else tail(clean(result.stdout, code_dir))
