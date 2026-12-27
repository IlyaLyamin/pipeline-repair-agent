"""Тесты читают готовые таблицы из PIPELINE_OUT, а без неё сами запускают пайплайн."""

import os
import subprocess
import sys
from pathlib import Path

import duckdb
import pytest

RUN = Path(__file__).resolve().parents[1] / "run.py"


@pytest.fixture(scope="session")
def con(tmp_path_factory):
    out = os.environ.get("PIPELINE_OUT")
    if out is None:
        out = tmp_path_factory.mktemp("out")
        subprocess.run([sys.executable, str(RUN), "--out", str(out)], check=True)
    connection = duckdb.connect()
    for path in Path(out).glob("*.parquet"):
        connection.execute(
            f"CREATE VIEW {path.stem} AS SELECT * FROM read_parquet('{path.as_posix()}')"
        )
    return connection
