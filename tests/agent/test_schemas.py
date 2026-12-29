"""Тесты контракта agent/schemas.py: только формы данных, без пайплайна и без LLM."""

import pathlib

import pytest
from pydantic import ValidationError

from pipeline_repair.agent.schemas import (
    CATEGORIES,
    Anomaly,
    Diagnosis,
    Edit,
    Patch,
    Triage,
    VerifierReport,
)


def test_zone_a_block_is_untouched():
    # Илья может поменять свои поля. Тогда упадёт здесь, а не в верификаторе.
    assert list(Anomaly.model_fields) == ["table", "column", "metric", "baseline", "current"]
    assert list(VerifierReport.model_fields) == [
        "visible_pass",
        "failed_stage",
        "error_excerpt",
        "anomalies",
        "policy_violations",
        "stage_ms",
    ]
    assert VerifierReport.model_fields["error_excerpt"].default == ""


def test_anomaly_allows_table_level_metric():
    assert Anomaly(table="stg_items", metric="row_count", baseline=1000, current=1000).column is None


def test_verifier_report_rejects_unknown_stage():
    with pytest.raises(ValidationError):
        VerifierReport(visible_pass=False, failed_stage="invariants")


@pytest.mark.parametrize(
    "path",
    [
        "pipeline/stg_items.py",
        "pipeline/io/csv_reader.py",
    ],
)
def test_edit_accepts_pipeline_files(path):
    assert Edit(file=path, search="a", replace="b").file == path


@pytest.mark.parametrize(
    "path",
    [
        "tests/test_stg_items.py",      # защищённая папка
        "data/raw/orders.csv",          # данные
        "pipeline.yaml",                # конфиг
        "baseline/hashes.json",
        "pipeline/../tests/test_x.py",  # выход через ..
        "target/pipeline/stg_items.py",  # путь от корня, а не от target/
        "/etc/passwd",
        "C:/x.py",
        "pipeline\\stg_items.py",       # windows-разделитель
        "pipeline/stg-items.py",        # дефис: такой модуль не импортируется
        "pipeline/stg_items.txt",
        "pipeline/stg items.py",
    ],
)
def test_edit_rejects_paths_outside_pipeline(path):
    with pytest.raises(ValidationError):
        Edit(file=path, search="a", replace="b")


def test_edit_rejects_empty_search():
    with pytest.raises(ValidationError):
        Edit(file="pipeline/x.py", search="", replace="b")


def test_edit_requires_replace():
    # Иначе забытое моделью поле молча становится удалением кода.
    with pytest.raises(ValidationError):
        Edit(file="pipeline/x.py", search="a")


def test_edit_replace_may_be_empty():
    assert Edit(file="pipeline/x.py", search="del x\n", replace="").replace == ""


def test_edit_error_message_is_readable_by_model():
    # Этот текст уходит обратно в промпт, поэтому проверяем формулировку.
    with pytest.raises(ValidationError, match="нужен путь вида pipeline/<имя>.py"):
        Edit(file="tests/test_x.py", search="a", replace="b")


PATCH_JSON = """
{
  "edits": [
    {
      "file": "pipeline/stg_items.py",
      "search": "df = load_items()\\ndf = df.dropna()",
      "replace": "df = load_items()\\ndf = df.dropna(subset=[\\"order_id\\"])"
    }
  ],
  "rationale": "dropna() без subset выкидывает строки из-за пустой категории"
}
"""


def test_edit_has_exactly_the_agreed_three_fields():
    assert set(Edit.model_fields) == {"file", "search", "replace"}


def test_multiline_search_survives_roundtrip():
    patch = Patch.model_validate_json(PATCH_JSON)
    # Файл-патч и обратно: ни один символ не должен поменяться, иначе
    # верифаер не найдёт search в файле.
    assert Patch.model_validate_json(patch.model_dump_json()) == patch
    assert patch.edits[0].search == "df = load_items()\ndf = df.dropna()"


def test_search_must_match_indentation():
    # Ловушка формата: в примере из переписки search без отступа, в теле
    # функции он даёт 0 совпадений, и такой патч отклоняется до запуска.
    source = "def build():\n    df = load_items()\n    df = df.dropna()\n    return df\n"
    flat = Patch.model_validate_json(PATCH_JSON).edits[0]
    assert source.count(flat.search) == 0

    indented = Edit(
        file="pipeline/stg_items.py",
        search="    df = load_items()\n    df = df.dropna()",
        replace='    df = load_items()\n    df = df.dropna(subset=["order_id"])',
    )
    assert source.count(indented.search) == 1
    assert '    df = df.dropna(subset=["order_id"])' in source.replace(
        indented.search, indented.replace
    )


def test_patch_needs_one_to_five_edits():
    five = [Edit(file=f"pipeline/s{i}.py", search="a", replace="b") for i in range(5)]
    assert len(Patch(edits=five).edits) == 5
    with pytest.raises(ValidationError):
        Patch(edits=[])
    with pytest.raises(ValidationError):
        Patch(edits=five + [Edit(file="pipeline/s5.py", search="a", replace="b")])


def test_rationale_is_optional_but_capped():
    edit = Edit(file="pipeline/s.py", search="a", replace="b")
    assert Patch(edits=[edit]).rationale == ""
    assert Patch(edits=[edit], rationale="я" * 300).rationale
    with pytest.raises(ValidationError):
        Patch(edits=[edit], rationale="я" * 301)


def test_patch_parses_llm_json():
    raw = (
        '{"edits": [{"file": "pipeline/stg_items.py",'
        ' "search": "df.price.astype(int)", "replace": "df.price.astype(float)"}],'
        ' "rationale": "цена дробная, int теряет копейки"}'
    )
    assert Patch.model_validate_json(raw).edits[0].replace == "df.price.astype(float)"


def test_triage_silent_incident_has_no_location():
    # Без traceback: шаг, файл и строка неизвестны, класс ставит наш разбор.
    triage = Triage(exception_type="SilentAnomaly", class_candidates=["silent_logic"])
    assert triage.step is None and triage.file is None and triage.line is None


def test_triage_requires_exception_type():
    with pytest.raises(ValidationError):
        Triage(step="stg_items")


def test_triage_rejects_class_outside_catalog():
    with pytest.raises(ValidationError):
        Triage(exception_type="E", class_candidates=["null_rate"])


def diag(**kw):
    base = {
        "category": "schema_drift",
        "file": "pipeline/stg_items.py",
        "line_start": 12,
        "line_end": 15,
        "root_cause": "колонка переименована в price_brl",
        "confidence": 0.7,
        "recoverable": True,
    }
    base.update(kw)
    return Diagnosis(**base)


def test_diagnosis_accepts_valid_hypothesis():
    assert diag().line_end == 15
    assert diag(line_start=7, line_end=7).line_start == 7


@pytest.mark.parametrize(
    "bad",
    [
        {"confidence": 1.01},
        {"confidence": -0.01},
        {"root_cause": "я" * 301},
        {"line_start": 15, "line_end": 12},
        {"line_start": 0, "line_end": 0},  # строки с 1, ноль обходил бы проверку порядка
    ],
)
def test_diagnosis_rejects_bad_values(bad):
    with pytest.raises(ValidationError):
        diag(**bad)


def test_diagnosis_requires_recoverable_flag():
    # Иначе забытое поле объявляет неисправимый инцидент исправимым.
    with pytest.raises(ValidationError):
        Diagnosis(
            category="silent_logic",
            file="pipeline/stg_items.py",
            line_start=1,
            line_end=2,
            root_cause="причина",
            confidence=0.5,
        )


@pytest.mark.parametrize("file", [None, ""])  # 7B шлёт "" вместо null
def test_recoverable_diagnosis_needs_location(file):
    with pytest.raises(ValidationError, match="для recoverable=true нужны"):
        Diagnosis(category="nulls", file=file, line_start=5, line_end=6,
                  root_cause="x", confidence=0.9, recoverable=True)


def test_unrecoverable_diagnosis_needs_no_location():
    # Исходный файл удалён: требовать путь значит заставлять модель его выдумать.
    d = Diagnosis(category="unrecoverable", root_cause="файл удалён",
                  confidence=0.9, recoverable=False)
    assert d.file is None and d.line_start is None and d.line_end is None


def test_unrecoverable_category_cannot_be_recoverable():
    with pytest.raises(ValidationError, match="не бывает recoverable"):
        diag(category="unrecoverable", recoverable=True)


def test_diagnosis_file_exists_checked_by_grounding_not_schema():
    # Схема не знает содержимого target/, поэтому имя файла не валидирует.
    assert diag(file="stg_items.py").file == "stg_items.py"


def test_category_has_seven_values():
    assert len(CATEGORIES) == 7
    assert "multi_fault" not in CATEGORIES


def test_categories_match_catalog_when_catalog_exists():
    # Каталог поломок готовит зона A. Пока файла нет — пропуск; когда
    # появится, тест сверит имена классов сам.
    catalog = pathlib.Path(__file__).resolve().parents[2] / "chaos" / "catalog.yaml"
    if not catalog.exists():
        pytest.skip("chaos/catalog.yaml ещё не создан")

    import yaml

    data = yaml.safe_load(catalog.read_text(encoding="utf-8")) or []
    incidents = data if isinstance(data, list) else data.get("incidents", [])
    incident_classes = {
        str(item["class"]) for item in incidents if isinstance(item, dict) and item.get("class")
    }
    assert incident_classes, "в каталоге нет ни одного класса"
    assert incident_classes - {"multi_fault"} == set(CATEGORIES)
