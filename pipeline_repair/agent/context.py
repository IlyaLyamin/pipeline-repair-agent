"""Пакет контекста для модели: триаж, отчёт, код шага и память.

Агенту видно только то, что видит Verifier. Ответы (chaos/catalog.yaml, oracle/,
baseline/stats.json) и сырые строки CSV в пакет не попадают.
"""

import json
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from pipeline_repair.agent.schemas import Triage
from pipeline_repair.agent.triage import triage_from_incident
from pipeline_repair.profiler.schema_diff import compare_headers
from pipeline_repair.sandbox.project import Project, load_project, read_headers

ROOT = Path(__file__).resolve().parents[2]
PIPELINE_YAML = ROOT / "target" / "pipeline.yaml"
PROMPTS = Path(__file__).resolve().parent / "prompts"

# Хвост лога: начало traceback для диагноза не нужно, а место падения в конце.
LOG_LIMIT = 4000
EXCERPT_LIMIT = 1200
CODE_LIMIT = 12000

DIAGNOSIS_SCHEMA = (
    '{"category": "schema_drift|type_format|nulls|join_fanout|filter_time|silent_logic|unrecoverable", '
    '"file": "pipeline/stg_items.py", "line_start": 1, "line_end": 1, '
    '"root_cause": "что сломалось", "confidence": 0.0, "recoverable": true}'
)
PATCH_SCHEMA = (
    '{"edits": [{"file": "pipeline/stg_items.py", "search": "старый фрагмент", '
    '"replace": "новый фрагмент"}], "rationale": "почему так"}'
)

# Что в промптах меняется для пайплайна из приложения. Для учебного они прежние, чтобы
# эксперименты можно было сравнивать. Правило про unrecoverable то же, что в agent/simple.py.
PROJECT_RULES = {
    "Файл pipeline/load_sources.py менять нельзя: через него читаются исходные файлы.": (
        "Менять можно только файлы, код которых дан ниже."
    ),
    "- unrecoverable: поломка не в коде, починить правкой шага нельзя.": (
        "- unrecoverable: нужные данные потеряны, и никакая правка кода их не вернёт, например\n"
        "  колонка пропала и замены ей нет. Придумывать значения нельзя.\n"
        "Исходные файлы менять нельзя. Если они изменились, но данные в них есть (новое имя\n"
        "колонки, другой формат, повторы строк), это не unrecoverable: код можно под них исправить."
    ),
    "Если поломка не в коде или назвать файл и строки нельзя, поставь recoverable=false,": (
        "Если данные потеряны, поставь recoverable=false и category=unrecoverable,"
    ),
}


@dataclass
class Context:
    """Всё, что агент знает о поломке до первой попытки."""

    incident: Path
    triage: Triage
    log: str
    report: dict
    code: dict[str, str] = field(default_factory=dict)  # pipeline/<имя>.py -> текст
    steps: list[str] = field(default_factory=list)      # порядок шагов из pipeline.yaml
    project: Project | None = None                      # поломка из приложения, если есть project.json


def read_prompt(name: str) -> str:
    """Текст промпта из agent/prompts: правила одинаковые для всех поломок."""
    return (PROMPTS / f"{name}.md").read_text(encoding="utf-8").strip()


def for_project(text: str, context: Context) -> str:
    """Для пайплайна из приложения: в примерах его файлы, а не файлы учебного пайплайна."""
    names = allowed_files(context)
    if not names:
        return text
    for old, new in PROJECT_RULES.items():
        text = text.replace(old, new)
    return text.replace("pipeline/stg_items.py", names[0])


def tail(text: str, limit: int) -> str:
    return text if len(text) <= limit else "..." + text[-limit:]


def describe_report(report: dict) -> str:
    """Отчёт для промпта: только этап, ошибка и отклонения, без служебных полей."""
    if not report:
        return ""
    short = {
        "failed_stage": report.get("failed_stage"),
        "error_excerpt": tail((report.get("error_excerpt") or "").strip(), EXCERPT_LIMIT),
        "anomalies": report.get("anomalies") or [],
    }
    return json.dumps(short, ensure_ascii=False)


def read_code(incident: Path, project: Project | None = None) -> dict[str, str]:
    """Код шагов из сломанной копии: ключи вида pipeline/stg_items.py.

    У поломки из приложения имена файлов любые, поэтому берём их из настроек.
    """
    broken = Path(incident) / "broken"
    if project:
        settings = project.settings
        # Отдельные скрипты друг от друга не зависят: соседние задачи модели только мешают.
        others = set(settings.files) - set(project.files) if settings.mode == "separate" else set()
        names = [
            name for name in settings.editable if name not in others and (broken / name).is_file()
        ]
    else:
        folder = broken / "pipeline"
        if not folder.is_dir():
            return {}
        names = [f"pipeline/{path.name}" for path in sorted(folder.glob("*.py"))]
    return {
        name: (broken / name).read_text(encoding="utf-8", errors="replace") for name in names
    }


def read_steps(project: Project | None = None) -> list[str]:
    """Порядок шагов: у проекта из настроек, у учебного пайплайна из pipeline.yaml."""
    if project:
        return [Path(task.file).stem for task in project.settings.tasks]
    try:
        data = yaml.safe_load(PIPELINE_YAML.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return []
    return [str(step.get("name")) for step in data.get("steps") or [] if step.get("name")]


def load(incident: Path, triage: Triage | None = None) -> Context:
    """Собрать контекст поломки. Triage считается сам, если его не передали."""
    incident = Path(incident)
    log_path = incident / "run.log"
    report_path = incident / "report.json"
    report = {}
    if report_path.exists():
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            report = {}
    project = load_project(incident)
    return Context(
        incident=incident,
        triage=triage or triage_from_incident(incident, project),
        log=tail(log_path.read_text(encoding="utf-8", errors="replace") if log_path.exists() else "", LOG_LIMIT),
        report=report,
        code=read_code(incident, project),
        steps=read_steps(project),
        project=project,
    )


def describe_changes(context: Context) -> str:
    """Какие колонки CSV пропали и появились. Только для поломок из приложения."""
    if not context.project or not context.project.norm.headers:
        return ""
    changes = compare_headers(context.project.norm.headers, read_headers(context.incident / "broken"))
    if not changes:
        return ""
    lines = [
        f"{item['table']}: "
        + (f"пропали колонки {', '.join(item['missing'])}" if item["missing"] else "ничего не пропало")
        + "; "
        + (f"появились колонки {', '.join(item['added'])}" if item["added"] else "новых колонок нет")
        for item in changes
    ]
    return "Изменения колонок в источнике:\n" + "\n".join(lines)


def allowed_files(context: Context) -> list[str] | None:
    """Какие файлы можно менять. None у учебного пайплайна: там закрыт только список PROTECTED."""
    if context.project and context.project.settings.editable:
        return [name for name in context.project.settings.editable if name in context.code]
    return None


def focus_files(context: Context, diagnosis=None, memory_files: list[str] | None = None) -> list[str]:
    """Какие файлы давать целиком: шаг из диагноза, иначе из триажа, плюс те, что уже правили."""
    names: list[str] = []
    for candidate in (
        getattr(diagnosis, "file", None),
        context.triage.file,
        *(memory_files or []),
    ):
        if candidate and candidate in context.code and candidate not in names:
            names.append(candidate)
    allowed = allowed_files(context)
    if allowed:
        names = [name for name in names if name in allowed]
    if not names:
        # Шаг не определён: даём все файлы, кроме загрузки данных, иначе модель слепая.
        names = allowed or [name for name in context.code if not name.endswith("load_sources.py")]
    return names


def describe_pipeline(context: Context, files: list[str]) -> str:
    """Порядок шагов и то, какие таблицы делает каждый: связь между файлами."""
    lines = []
    for number, step in enumerate(context.steps, 1):
        mark = " <- здесь поломка" if any(Path(name).stem == step for name in files) else ""
        lines.append(f"{number}. {step}{mark}")
    return "\n".join(lines)


def code_text(context: Context, files: list[str]) -> str:
    """Код выбранных шагов целиком: файлы шагов короткие, резать по строкам не нужно."""
    chunks = [f"=== {name} ===\n{context.code[name]}" for name in files if name in context.code]
    return tail("\n\n".join(chunks), CODE_LIMIT)


def describe_triage(context: Context) -> str:
    """Что уже известно без модели: шаг, ошибка, строки, возможные классы."""
    triage = context.triage
    return json.dumps(
        {
            "step": triage.step,
            "exception_type": triage.exception_type,
            "file": triage.file,
            "line": triage.line,
            "class_candidates": triage.class_candidates,
        },
        ensure_ascii=False,
    )


def assemble(sections: list[tuple[str, str]]) -> tuple[list[dict], dict[str, str]]:
    """Склеить разделы в одно сообщение и вернуть их же по ключам для context_tokens."""
    parts: dict[str, str] = {}
    blocks: list[str] = []
    for key, text in sections:
        if not text:
            continue
        parts[key] = text
        blocks.append(text)
    return [{"role": "user", "content": "\n\n".join(blocks)}], parts


def diagnose_messages(context: Context) -> tuple[list[dict], dict[str, str]]:
    """Промпт диагноста: правила, триаж, лог, отчёт, код и формат ответа."""
    files = focus_files(context)
    sections = [
        ("rules", for_project(read_prompt("diagnose"), context)),
        ("log", "Что известно без модели:\n" + describe_triage(context)),
        ("log", "Лог падения:\n" + context.log if context.log else ""),
        ("report", "Отчёт проверки:\n" + describe_report(context.report)),
        ("report", describe_changes(context)),
        ("code", "Порядок шагов:\n" + describe_pipeline(context, files) + "\n\nКод пайплайна:\n" + code_text(context, files)),
        ("schema", "Формат ответа:\n" + for_project(DIAGNOSIS_SCHEMA, context)),
    ]
    return assemble(_merge_same_keys(sections))


def fix_messages(diagnosis, context: Context, memory: str, files: list[str]) -> tuple[list[dict], dict[str, str]]:
    """Промпт фиксера: правила, диагноз, отчёт, код, память и формат ответа."""
    sections = [
        ("rules", for_project(read_prompt("fix"), context)),
        ("log", "Диагноз:\n" + json.dumps(diagnosis.model_dump(), ensure_ascii=False)),
        ("log", "Лог падения:\n" + context.log if context.log else ""),
        ("report", "Отчёт проверки:\n" + describe_report(context.report)),
        ("report", describe_changes(context)),
        ("code", "Порядок шагов:\n" + describe_pipeline(context, files) + "\n\nКод пайплайна:\n" + code_text(context, files)),
        ("memory", memory),
        ("schema", "Формат ответа:\n" + for_project(PATCH_SCHEMA, context)),
    ]
    return assemble(_merge_same_keys(sections))


def _merge_same_keys(sections: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Два раздела с ключом log склеиваем: в parts один ключ считается один раз."""
    merged: list[tuple[str, str]] = []
    for key, text in sections:
        if not text:
            continue
        for index, (known, previous) in enumerate(merged):
            if known == key:
                merged[index] = (key, previous + "\n\n" + text)
                break
        else:
            merged.append((key, text))
    return merged


def file_lines(incident: Path, file: str) -> int:
    """Сколько строк в файле шага: для проверки, что диагноз не указывает за конец файла."""
    path = Path(incident) / "broken" / file
    if not path.is_file():
        return 0
    return len(path.read_text(encoding="utf-8", errors="replace").splitlines())
