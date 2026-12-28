"""Verifier: проверить патч агента на копии сломанного пайплайна.

    report = verify(Path("chaos/incidents/inc_01"), patch)

Этапы идут по порядку, на первой ошибке проверка останавливается:
policy, apply, lint, run, tests, checks. Последние три выполняет run_checks.
Эталонных хешей Verifier не знает: visible_pass значит только, что прошли видимые проверки.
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
from sandbox.runner import clean, run_checks, tail

# Только настоящие ошибки: синтаксис и неизвестные имена. К стилю не придираемся.
LINT_RULES = "E9,F63,F7,F82"


def verify(incident: Path, patch: Patch) -> VerifierReport:
    """Применить патч к копии incident/broken и вернуть отчёт. Папка инцидента не меняется."""
    broken = incident / "broken"
    violations = find_violations(patch, broken)
    if violations:
        return VerifierReport(
            visible_pass=False, failed_stage="policy", policy_violations=violations
        )

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        patched = Path(tmp) / "patched"
        shutil.copytree(broken, patched, ignore=shutil.ignore_patterns("__pycache__"))
        try:
            change_code(patched, patch.edits)
        except ValueError as error:
            return VerifierReport(
                visible_pass=False, failed_stage="apply", error_excerpt=str(error)
            )

        lint_errors = lint(patched)
        if lint_errors:
            return VerifierReport(
                visible_pass=False, failed_stage="lint", error_excerpt=lint_errors
            )

        # Сырые таблицы не сверяем: патч чинит код, а источник остаётся сломанным.
        report, _ = run_checks(patched, incident / "data", Path(tmp) / "work", RESULT_TABLES)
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
