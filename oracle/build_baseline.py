"""Построить эталон: python oracle/build_baseline.py

Запускает исправный пайплайн дважды. Если хеши совпали, сохраняет:
  baseline/stats.json          статистика, её может видеть агент
  oracle/reference_hashes.json эталонные хеши, агенту их показывать нельзя
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

from hashing import hash_run

ROOT = Path(__file__).resolve().parents[1]


def run_once(out: Path) -> dict[str, str]:
    command = [sys.executable, str(ROOT / "target" / "run.py"), "--out", str(out)]
    subprocess.run(command, check=True, cwd=ROOT)
    return hash_run(out)


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        first = run_once(Path(tmp) / "first")
        second = run_once(Path(tmp) / "second")
        different = [table for table in first if first[table] != second[table]]
        if different:
            sys.exit(f"Хеши двух запусков не совпали: {different}")
        stats = (Path(tmp) / "first" / "stats.json").read_text(encoding="utf-8")

    (ROOT / "baseline" / "stats.json").write_text(stats, encoding="utf-8")
    hashes = json.dumps(first, indent=2)
    (ROOT / "oracle" / "reference_hashes.json").write_text(hashes, encoding="utf-8")
    print("Хеши двух запусков совпали, эталон сохранён")


if __name__ == "__main__":
    main()
