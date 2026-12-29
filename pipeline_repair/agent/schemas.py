import re
from typing import Literal, get_args

from pydantic import BaseModel, Field, field_validator, model_validator


class Anomaly(BaseModel):
    table: str                     # stg_items
    column: str | None = None      # price; None, если метрика по всей таблице
    metric: Literal["row_count", "null_share", "sum"]
    baseline: float                # значение на здоровом пайплайне
    current: float                 # значение сейчас


class VerifierReport(BaseModel):
    visible_pass: bool
    failed_stage: Literal["policy", "apply", "lint", "run", "tests", "checks"] | None = None
    error_excerpt: str = ""
    anomalies: list[Anomaly] = []
    policy_violations: list[str] = []
    # Сколько миллисекунд занял каждый этап проверки. Только для лога: exclude=True
    # убирает поле из model_dump(), поэтому оно не попадает в промпт модели.
    stage_ms: dict[str, float] = Field(default_factory=dict, exclude=True)


Category = Literal[
    "schema_drift",
    "type_format",
    "nulls",
    "join_fanout",
    "filter_time",
    "silent_logic",
    "unrecoverable",
]

CATEGORIES: tuple[str, ...] = get_args(Category)

PIPELINE_FILE = re.compile(r"pipeline/[A-Za-z0-9_]+(/[A-Za-z0-9_]+)*\.py")


# Правка в любом пайплайне из приложения. Какие файлы можно менять, решает sandbox/policy.py.
class CodeEdit(BaseModel):
    file: str      
    search: str    
    replace: str 

    @field_validator("search")
    @classmethod
    def _not_empty(cls, value: str) -> str:
        if not value:
            raise ValueError("search не может быть пустым")
        return value


# Правка в учебном пайплайне target/: путь известен заранее.
class Edit(CodeEdit):
    @field_validator("file")
    @classmethod
    def _only_pipeline(cls, value: str) -> str:
        if not PIPELINE_FILE.fullmatch(value):
            raise ValueError(f"нужен путь вида pipeline/<имя>.py от target/, получено {value!r}")
        return value


class CodePatch(BaseModel):
    edits: list[CodeEdit] = Field(min_length=1, max_length=5)
    rationale: str = Field(default="", max_length=300)    # для лога


class Patch(CodePatch):
    edits: list[Edit] = Field(min_length=1, max_length=5)


class Triage(BaseModel):
    step: str | None = None     
    exception_type: str        # без traceback ставится маркер SilentAnomaly
    file: str | None = None
    line: int | None = None
    class_candidates: list[Category] = []


class Diagnosis(BaseModel):
    category: Category
    file: str | None = None   
    line_start: int | None = Field(default=None, ge=1)   # строки считаются с 1
    line_end: int | None = Field(default=None, ge=1)
    root_cause: str = Field(max_length=300)
    confidence: float = Field(ge=0, le=1)
    recoverable: bool            # флажок, чинить или эскалировать

    @model_validator(mode="after")
    def _consistent(self):
        if self.line_start is not None and self.line_end is not None and self.line_end < self.line_start:
            raise ValueError("line_end должен быть >= line_start")
        if self.recoverable and (not self.file or self.line_start is None or self.line_end is None):
            raise ValueError("для recoverable=true нужны file, line_start, line_end")
        if self.recoverable and self.category == "unrecoverable":
            raise ValueError("unrecoverable не бывает recoverable=true")
        return self
