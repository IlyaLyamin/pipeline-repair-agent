"""Настройки одного пайплайна. Их задают в приложении один раз и меняют при необходимости.

Хранятся в app_data/, отдельно от папки пайплайна: агент не может ослабить свою же проверку.
"""

import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from pipeline_repair.profiler.stats import Limit


class Task(BaseModel):
    """Один скрипт: путь от папки пайплайна и аргументы запуска."""

    file: str
    title: str = ""
    args: str = ""


class ColumnRule(BaseModel):
    """Свои допуски колонки. None значит, что берём общий допуск."""

    check: bool = True
    sum_pct: float | None = Field(default=None, ge=0)
    null_pp: float | None = Field(default=None, ge=0)


class TableRule(BaseModel):
    check: bool = True
    rows_pct: float | None = Field(default=None, ge=0)
    columns: dict[str, ColumnRule] = {}


class StatsSettings(BaseModel):
    enabled: bool = True
    rows_pct: float = Field(default=10, ge=0)  # на сколько % может измениться число строк
    sum_pct: float = Field(default=10, ge=0)  # на сколько % может измениться сумма колонки
    null_pp: float = Field(default=1, ge=0)  # на сколько процентных пунктов доля пустых
    tables: dict[str, TableRule] = {}

    def limit(self, table: str, column: str | None, metric: str) -> Limit | None:
        """Допуск для одного числа: сначала свой, потом общий. None: не проверяем."""
        rule = self.tables.get(table, TableRule())
        if not rule.check:
            return None
        if column is None:
            return Limit(self._pick(rule.rows_pct, self.rows_pct) / 100)
        own = rule.columns.get(column, ColumnRule())
        if not own.check:
            return None
        if metric == "sum":
            return Limit(self._pick(own.sum_pct, self.sum_pct) / 100)
        return Limit(0.0, self._pick(own.null_pp, self.null_pp) / 100)

    @staticmethod
    def _pick(own: float | None, common: float) -> float:
        return common if own is None else own


class AgentSettings(BaseModel):
    model: str = ""  # ключ модели из списка приложения
    start: Literal["manual", "auto"] = "manual"  # запускать агента по кнопке или сразу при падении
    apply: Literal["manual", "auto"] = "manual"  # применять правку после подтверждения или сразу


class Schedule(BaseModel):
    """Когда запускать пайплайн без человека."""

    kind: Literal["off", "interval", "daily"] = "off"
    minutes: int = Field(default=60, ge=1, le=10080)  # для interval
    time: str = Field(default="06:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")  # для daily
    days: list[int] = [0, 1, 2, 3, 4, 5, 6]  # для daily, 0 это понедельник

    @field_validator("days")
    @classmethod
    def _days(cls, value: list[int]) -> list[int]:
        if not value or not set(value) <= set(range(7)):
            raise ValueError("нужен хотя бы один день недели")
        return sorted(set(value))


class PipelineSettings(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    folder: str
    # chain: шаги зависят друг от друга, после падения остальные не запускаются.
    # separate: в папке отдельные скрипты, у каждого свой запуск.
    mode: Literal["chain", "separate"] = "chain"
    tasks: list[Task] = Field(min_length=1)
    editable: list[str] = []  # какие файлы агенту можно менять
    db: str = ""  # путь к базе DuckDB, от папки пайплайна или полный
    tests: str = ""  # папка или файл с тестами pytest
    python: str = ""  # чем запускать скрипты, пусто: тем же Python, что и приложение
    timeout: int = Field(default=120, ge=1, le=7200)
    restore_db: bool = True  # вернуть базу, если запуск упал
    stats: StatsSettings = StatsSettings()
    agent: AgentSettings = AgentSettings()
    schedule: Schedule = Schedule()

    @field_validator("tests", "db", "python", "folder")
    @classmethod
    def _strip(cls, value: str) -> str:
        # Проводник Windows копирует путь в кавычках.
        return value.strip().strip('"')

    @property
    def root(self) -> Path:
        return Path(self.folder)

    @property
    def db_path(self) -> Path | None:
        # Полный путь при сложении заменяет папку, поэтому работают оба варианта.
        return self.root / self.db if self.db else None

    @property
    def files(self) -> list[str]:
        return [task.file for task in self.tasks]


# После этих слов в SQL стоит имя таблицы, которую скрипт меняет.
WRITES = (
    r"(?:CREATE\s+(?:OR\s+REPLACE\s+)?TABLE(?:\s+IF\s+NOT\s+EXISTS)?"
    r"|INSERT\s+(?:OR\s+\w+\s+)?INTO|UPDATE|DELETE\s+FROM|MERGE\s+INTO|TRUNCATE(?:\s+TABLE)?)\s+"
)


def written_tables(code: str, tables: list[str]) -> list[str]:
    """Какие из таблиц меняет скрипт. Если по тексту не понять, возвращаем все.

    Нужно, когда запущен один скрипт: за чужие таблицы он не отвечает.
    """
    found = []
    for table in tables:
        name = r"\.".join(f'"?{re.escape(part)}"?' for part in table.split("."))
        if re.search(WRITES + r'(?:"?\w+"?\.)?' + name + r"(?!\w)", code, re.IGNORECASE):
            found.append(table)
    return found or tables
