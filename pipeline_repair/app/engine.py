"""Запуски, починка, применение правки и откат. Сервер только вызывает эти функции."""

import difflib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

from pipeline_repair.agent.schemas import CodePatch
from pipeline_repair.app import models, storage
from pipeline_repair.profiler.database import DatabaseError, read_stats
from pipeline_repair.sandbox.edits import change_code
from pipeline_repair.sandbox.project import (
    Norm,
    Outcome,
    Project,
    ProjectError,
    check_project,
    copy_db,
    copy_folder,
    find_full_paths,
    read_headers,
)
from pipeline_repair.sandbox.settings import PipelineSettings

ROOT = storage.ROOT
ACTIVE = ("starting", "working")  # агент ещё не закончил
GIVEN_UP = ("gave_up", "escalated", "rejected", "cancelled", "rolled_back")
_busy: dict[str, str] = {}  # пайплайн -> чем занят
_workers: dict[str, subprocess.Popen] = {}


class Refused(Exception):
    """Действие сейчас невозможно. Текст показываем пользователю."""


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def busy_with(pid: str) -> str | None:
    return _busy.get(pid)


def take(pid: str, action: str) -> None:
    with storage.LOCK:
        if pid in _busy:
            raise Refused(f"Подождите: {_busy[pid]}")
        _busy[pid] = action


def release(pid: str) -> None:
    _busy.pop(pid, None)


def in_background(pid: str, work, *args) -> None:
    def target() -> None:
        try:
            work(*args)
        except Exception:  # noqa: BLE001
            # Поток не должен умереть молча и оставить пайплайн занятым.
            traceback.print_exc()
            release(pid)

    threading.Thread(target=target, daemon=True).start()


def recover() -> None:
    """После перезапуска приложения: то, что шло в момент остановки, отмечаем прерванным."""
    for pid in storage.list_pipelines():
        for rid in storage.list_runs(pid)[:20]:
            run = storage.load_run(pid, rid)
            repair = run.get("repair")
            if run["status"] == "running":
                run |= {"status": "stopped", "error": "Приложение закрыли во время запуска."}
            elif repair and repair["status"] in ACTIVE:
                repair |= {"status": "error", "error": "Приложение закрыли во время починки."}
            else:
                continue
            storage.save_run(run)


# Запуск


def start_run(
    pid: str, files: list[str] | None = None, trigger: str = "manual", parent: str = ""
) -> str:
    """Запустить весь пайплайн или только перечисленные скрипты. Возвращает id запуска."""
    settings = storage.load_settings(pid)
    files = files or settings.files
    unknown = [file for file in files if file not in settings.files]
    if unknown:
        raise Refused(f"Скрипта нет в настройках: {', '.join(unknown)}")
    if not settings.root.is_dir():
        raise Refused(f"Папки нет: {settings.root}")
    take(pid, "идёт запуск")
    try:
        run = new_run(pid, settings, files, trigger, parent)
    except BaseException:
        release(pid)
        raise
    in_background(pid, execute, run, settings)
    return run["id"]


def new_run(
    pid: str, settings: PipelineSettings, files: list[str], trigger: str, parent: str
) -> dict:
    rid = datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]
    run = {
        "id": rid,
        "pipeline": pid,
        "trigger": trigger,
        "parent": parent,
        "started": now(),
        "ms": None,
        "status": "running",  # running, ok, failed, anomaly, stopped
        "stage": "run",
        "full": set(files) == set(settings.files),
        "tasks": [{"file": f, "status": "waiting", "ms": None, "log": ""} for f in files],
        "checks": [],
        "repair": None,
    }
    # Копию базы держим только для последнего запуска, иначе они займут весь диск.
    for old in storage.list_runs(pid):
        shutil.rmtree(storage.run_dir(pid, old) / "before", ignore_errors=True)
        clean_repairs(pid, old)
    storage.save_run(run)
    return run


def clean_repairs(pid: str, rid: str) -> None:
    """Убрать из старых починок тяжёлые копии. Логи, правка и старый код остаются."""
    for folder in (storage.run_dir(pid, rid) / "repairs").glob("*/incident"):
        shutil.rmtree(folder / "broken", ignore_errors=True)
        shutil.rmtree(folder / "db", ignore_errors=True)


def saved_db(pid: str, rid: str) -> Path:
    return storage.run_dir(pid, rid) / "before" / "db"


def execute(run: dict, settings: PipelineSettings) -> None:
    pid, rid = run["pipeline"], run["id"]
    start = time.perf_counter()
    source = settings.db_path
    after = None
    try:
        # Код запоминаем: правку можно предлагать только к тому, что запускалось.
        run["code"] = read_code(settings)
        run["db_before"] = bool(source) and copy_db(source, saved_db(pid, rid))

        def on_change(tasks: list, stage: str) -> None:
            run["tasks"] = [task.model_dump() for task in tasks]
            run["stage"] = stage
            storage.save_run(run)

        norm = storage.load_norm(pid)
        files = [task["file"] for task in run["tasks"]]
        outcome = check_project(
            settings, files, norm, settings.root, source, on_change=on_change
        )
        report = outcome.report
        status = {None: "ok", "checks": "anomaly"}.get(report.failed_stage, "failed")
        run |= {
            "status": status,
            "stage": report.failed_stage,
            "tasks": [task.model_dump() for task in outcome.tasks],
            "report": report.model_dump(),
            "stage_ms": report.stage_ms,
            "checks": outcome.checks,
            "tests_log": outcome.tests_log,
            "note": outcome.note,
            "stats": outcome.stats,
        }
        if status == "failed" and settings.restore_db and source:
            copy_db(saved_db(pid, rid), source)
            run["db_restored"] = True
        if status == "ok":
            run["norm_added"] = grow_norm(pid, rid, outcome, settings)
        after = settings.agent.start if status in ("failed", "anomaly") else None
    except (OSError, ProjectError) as error:
        run |= {"status": "stopped", "error": f"Запуск прерван: {error}"}
    finally:
        run["ms"] = round((time.perf_counter() - start) * 1000)
        if run["status"] == "running":
            run |= {"status": "stopped", "error": "Внутренняя ошибка, подробности в окне сервера."}
        storage.save_run(run)
        release(pid)
    if run["trigger"] == "auto_fix" and run["status"] != "ok":
        # Правку применили без человека, а настоящий запуск её не подтвердил: возвращаем как было.
        rollback(pid, run["parent"], "Запуск после правки не прошёл, старая версия возвращена.")
    elif after == "auto" and run["trigger"] in ("manual", "schedule"):
        try:
            if run["trigger"] == "schedule" and already_tried(pid, run):
                run["agent_tried"] = True
                raise Refused(
                    "эту же ошибку уже разбирали, и правка не прижилась. "
                    "Попробовать ещё раз можно кнопкой."
                )
            start_repair(pid, rid, settings.agent.model)
        except (Refused, ValueError) as error:
            run["repair_refused"] = str(error)
            storage.save_run(run)


def read_code(settings: PipelineSettings) -> dict[str, str]:
    files = dict.fromkeys([*settings.files, *settings.editable])
    return {
        file: (settings.root / file).read_text(encoding="utf-8", errors="replace")
        for file in files
        if (settings.root / file).is_file()
    }


def grow_norm(pid: str, rid: str, outcome: Outcome, settings: PipelineSettings) -> list[str]:
    """Добавить в норму таблицы, которых там не было. Старые числа меняет только человек.

    Заголовки CSV обновляем всегда: это подсказка агенту, а не проверка.
    """
    norm = storage.load_norm(pid)
    added = [table for table in outcome.stats or {} if table not in norm.stats]
    norm.stats |= {table: outcome.stats[table] for table in added}
    norm.headers = read_headers(settings.root)
    if added or not norm.saved:
        norm.saved, norm.run_id = now(), rid
    storage.save_norm(pid, norm)
    return added


def accept_norm(pid: str) -> None:
    """Человек решил, что сейчас в базе всё правильно: сделать это нормой."""
    settings = storage.load_settings(pid)
    if busy_with(pid):
        raise Refused(f"Подождите: {busy_with(pid)}")
    if not settings.db_path:
        raise Refused("Сначала укажите путь к базе в настройках")
    try:
        stats = read_stats(settings.db_path)
    except DatabaseError as error:
        raise Refused(str(error)) from error
    runs = storage.list_runs(pid)
    storage.save_norm(
        pid,
        Norm(
            saved=now(),
            run_id=runs[0] if runs else "",
            stats=stats,
            headers=read_headers(settings.root),
        ),
    )
    if runs:
        run = storage.load_run(pid, runs[0])
        if run["status"] == "anomaly":
            run |= {"status": "ok", "accepted": True}
            storage.save_run(run)


# Починка


def why_not_repair(pid: str, run: dict) -> str | None:
    """Почему этот запуск сейчас нельзя чинить. None, если можно."""
    if run["status"] not in ("failed", "anomaly"):
        return "Чинить нечего: запуск не упал."
    settings = storage.load_settings(pid)
    if storage.list_runs(pid)[0] != run["id"]:
        files = {task["file"] for task in run["tasks"]}
        # Упавший отдельный скрипт базу не изменил, поэтому его можно чинить и после других.
        clean = run["status"] == "failed" and (run.get("db_restored") or not settings.db)
        if settings.mode != "separate" or not clean or latest_of(pid, files) != run["id"]:
            return "После него уже были другие запуски. Запустите ещё раз."
    if read_code(settings) != run.get("code"):
        return "Код с тех пор изменился. Запустите ещё раз."
    if not settings.editable:
        return "В настройках не отмечено ни одного файла, который агенту можно менять."
    return None


def why_wait(pid: str) -> str | None:
    """Почему запуск по расписанию сейчас надо пропустить. None, если можно запускать."""
    if busy_with(pid):
        return busy_with(pid)
    for rid in storage.list_runs(pid)[:20]:
        run = storage.load_run(pid, rid)
        waiting = run["repair"] and run["repair"]["status"] == "proposed"
        # Новый запуск сделал бы правку устаревшей. Если она уже устарела, ждать незачем.
        if waiting and why_not_repair(pid, run) is None:
            return "правка агента ждёт вашего решения"
    return None


def already_tried(pid: str, run: dict) -> bool:
    """Агент уже не справился с этой же ошибкой. Иначе расписание звало бы его каждый раз."""

    def error(item: dict) -> tuple:
        excerpt = (item.get("report") or {}).get("error_excerpt")
        return item["status"], item["stage"], item.get("code"), excerpt

    for rid in storage.list_runs(pid)[1:20]:
        old = storage.load_run(pid, rid)
        if old["status"] == "ok":
            return False
        ended = (old["repair"] or {}).get("status") in GIVEN_UP
        if (ended or old.get("agent_tried")) and error(old) == error(run):
            return True
    return False


def latest_of(pid: str, files: set[str]) -> str | None:
    for rid in storage.list_runs(pid):
        if files & {task["file"] for task in storage.load_run(pid, rid)["tasks"]}:
            return rid
    return None


def start_repair(pid: str, rid: str, model_key: str) -> None:
    model = models.find(model_key)
    run = storage.load_run(pid, rid)
    reason = why_not_repair(pid, run)
    if reason:
        raise Refused(reason)
    settings = storage.load_settings(pid)
    full = find_full_paths(settings)
    if full == ["PIPELINE_DB"]:
        raise Refused(
            "База лежит вне папки пайплайна, а скрипты не читают переменную PIPELINE_DB. "
            "Без этого проверка на копии невозможна."
        )
    if full:
        raise Refused(
            f"В файлах записан полный путь к папке или базе: {', '.join(full)}. На копии такой "
            "скрипт изменил бы настоящие данные. Сделайте путь относительным или возьмите его "
            "из переменной PIPELINE_DB."
        )
    take(pid, "работает агент")
    try:
        number = (run["repair"] or {}).get("number", 0) + 1
        run["repair"] = {
            "number": number,
            "model": model.model_dump(),
            "status": "starting",
            "started": now(),
        }
        storage.save_run(run)
        folder = storage.run_dir(pid, rid) / "repairs" / str(number)
        build_incident(pid, run, settings, folder / "incident")
        worker = open_worker(folder, model)
        _workers[pid] = worker
        run["repair"]["status"] = "working"
        storage.save_run(run)
    except BaseException as error:
        run["repair"] |= {"status": "error", "error": str(error)}
        storage.save_run(run)
        release(pid)
        raise
    in_background(pid, watch, pid, rid, settings, folder, worker)


def build_incident(pid: str, run: dict, settings: PipelineSettings, incident: Path) -> None:
    """Папка поломки в том же виде, что chaos/incidents, поэтому её поймёт любой наш агент."""
    copy_folder(settings, incident / "broken")
    (incident / "data").mkdir()
    db = ""
    if settings.db_path:
        latest = storage.list_runs(pid)[0] == run["id"]
        source = saved_db(pid, run["id"]) if latest else settings.db_path
        if copy_db(source, incident / "db" / "before"):
            db = "db/before"
    project = Project(
        settings=settings,
        files=[task["file"] for task in run["tasks"]],
        norm=storage.load_norm(pid),
        db=db,
    )
    storage.write_json(incident / "project.json", project)
    storage.write_json(incident / "report.json", run["report"])
    log = "\n".join(task["log"] for task in run["tasks"])
    (incident / "run.log").write_text(log, encoding="utf-8")


def open_worker(folder: Path, model: models.Model) -> subprocess.Popen:
    # Агент может лежать в папке, откуда запустили приложение. Скриптам пользователя эти пути не
    # нужны, поэтому прежний PYTHONPATH запоминаем: его вернёт script_env в sandbox/project.py.
    places = [str(ROOT), os.getcwd()] if storage.IN_REPO else [os.getcwd()]
    before = os.environ.get("PYTHONPATH", "")
    env = dict(
        os.environ,
        PYTHONUTF8="1",
        PYTHONPATH=os.pathsep.join([*places, before] if before else places),
        PIPELINE_OLD_PYTHONPATH=before,
    )
    env.pop("OLLAMA_HOST", None)
    if model.host:
        env["OLLAMA_HOST"] = model.host
    with open(folder / "worker.log", "w", encoding="utf-8") as log:
        return subprocess.Popen(
            [sys.executable, "-m", "pipeline_repair.app.worker", str(folder), model.name],
            cwd=folder,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
        )


def watch(
    pid: str, rid: str, settings: PipelineSettings, folder: Path, worker: subprocess.Popen
) -> None:
    """Дождаться агента и записать, чем всё кончилось."""
    code = worker.wait()
    _workers.pop(pid, None)
    run = storage.load_run(pid, rid)
    repair = run["repair"]
    try:
        if repair["status"] == "cancelling":
            repair["status"] = "cancelled"
            return
        records = storage.read_lines(folder / "logs" / "incidents.jsonl")
        if code != 0 or not records:
            repair |= {"status": "error", "error": explain(folder / "worker.log", repair["model"])}
            return
        result = records[-1]
        repair["status"] = {"fixed": "proposed", "escalated": "escalated"}.get(
            result["outcome"], "gave_up"
        )
        repair["reason"] = last_reason(folder)
        if repair["status"] == "proposed":
            repair["patch"] = result["patch"]
            repair["diff"] = make_diff(folder / "incident" / "broken", result["patch"]["edits"])
            check = storage.read_json(folder / "incident" / "last_check.json")
            repair |= {"checks": check["checks"], "note": check["note"]}
    finally:
        repair["finished"] = now()
        storage.save_run(run)
        release(pid)
    if repair["status"] == "proposed" and settings.agent.apply == "auto":
        if can_auto_apply(settings, repair):
            apply(pid, rid, automatic=True)
        else:
            repair["manual_reason"] = (
                "Сверять было не с чем, поэтому решение за вами: нет ни тестов, ни нормы."
            )
            storage.save_run(run)


def can_auto_apply(settings: PipelineSettings, repair: dict) -> bool:
    """Без тестов и статистики проверка видит только, что скрипт не упал. Этого мало."""
    return bool(settings.tests or repair.get("checks"))


def last_reason(folder: Path) -> str:
    """Причина поломки: из диагноза, а если агент его не ставит, из последнего ответа."""
    events = storage.read_lines(folder / "events.jsonl")
    for kind in ("diagnosis", "answer"):
        reasons = [e.get("reason") for e in events if e["kind"] == kind and e.get("reason")]
        if reasons:
            return reasons[-1]
    return ""


def explain(log: Path, model: dict) -> str:
    """Короткая причина, почему агент сам упал."""
    text = log.read_text(encoding="utf-8", errors="replace")
    lowered = text.lower()
    if any(sign in lowered for sign in ("connecterror", "connectionerror", "failed to connect")):
        if model["host"]:
            return f"Нет связи с {model['host']}. Проверьте, что сервер включён и туннель открыт."
        return "Ollama не отвечает. Запустите её и попробуйте ещё раз."
    if "not found" in lowered and "model" in lowered:
        return f"Модель {model['name']} не скачана."
    if "timeout" in lowered:
        return "Модель не ответила вовремя."
    lines = [line for line in text.splitlines() if line.strip()]
    return f"Агент остановился с ошибкой: {lines[-1] if lines else 'без текста'}"


def make_diff(folder: Path, edits: list[dict]) -> list[dict]:
    """Построчные отличия по каждому файлу, с тремя строками вокруг."""
    texts: dict[str, list[str]] = {}
    for edit in edits:
        old = (folder / edit["file"]).read_text(encoding="utf-8")
        texts.setdefault(edit["file"], [old, old])
        texts[edit["file"]][1] = texts[edit["file"]][1].replace(edit["search"], edit["replace"])
    result = []
    for file, (old, new) in texts.items():
        lines, left, right = [], 0, 0
        for line in list(difflib.unified_diff(old.splitlines(), new.splitlines(), n=3))[2:]:
            if line.startswith("@@"):
                _, before, after, _ = line.split(" ", 3)
                left = int(before[1:].split(",")[0])
                right = int(after[1:].split(",")[0])
                lines.append({"kind": "gap", "text": ""})
                continue
            kind = {"-": "old", "+": "new"}.get(line[0], "same")
            lines.append(
                {
                    "kind": kind,
                    "left": left if kind != "new" else None,
                    "right": right if kind != "old" else None,
                    "text": line[1:],
                }
            )
            left += kind != "new"
            right += kind != "old"
        result.append({"file": file, "lines": lines})
    return result


def cancel_repair(pid: str, rid: str) -> None:
    worker = _workers.get(pid)
    run = storage.load_run(pid, rid)
    if not worker or not run["repair"] or run["repair"]["status"] not in ACTIVE:
        raise Refused("Агент сейчас не работает")
    run["repair"]["status"] = "cancelling"
    storage.save_run(run)
    worker.terminate()


# Решение человека


def proposed(pid: str, rid: str) -> dict:
    run = storage.load_run(pid, rid)
    if not run["repair"] or run["repair"]["status"] != "proposed":
        raise Refused("Предложенной правки уже нет")
    return run


def reject(pid: str, rid: str) -> None:
    run = proposed(pid, rid)
    run["repair"]["status"] = "rejected"
    storage.save_run(run)


def apply(pid: str, rid: str, automatic: bool = False) -> str:
    """Записать правку в настоящие файлы и запустить те же скрипты ещё раз."""
    run = proposed(pid, rid)
    reason = why_not_repair(pid, run)
    if reason:
        raise Refused(reason)
    settings = storage.load_settings(pid)
    repair = run["repair"]
    edits = CodePatch.model_validate(repair["patch"]).edits
    old = storage.run_dir(pid, rid) / "repairs" / str(repair["number"]) / "old"
    latest = storage.list_runs(pid)[0] == rid
    take(pid, "применяется правка")
    try:
        files = list(dict.fromkeys(edit.file for edit in edits))
        for file in files:
            (old / file).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(settings.root / file, old / file)
        # После тихой поломки в базе остались неверные данные, начинаем с базы до запуска.
        if run["status"] == "anomaly" and latest and settings.db_path:
            copy_db(saved_db(pid, rid), settings.db_path)
        change_code(settings.root, edits)
        repair["status"] = "applied"
        repair["old_headers"] = storage.load_norm(pid).headers
        repair["automatic"] = automatic
        repair["applied_code"] = {
            file: (settings.root / file).read_text(encoding="utf-8") for file in files
        }
        storage.save_run(run)
    finally:
        release(pid)
    trigger = "auto_fix" if automatic else "fix"
    # Под замком: новый запуск не должен успеть откатить правку, пока мы о ней не записали.
    with storage.LOCK:
        repair["result_run"] = start_run(
            pid, [task["file"] for task in run["tasks"]], trigger, rid
        )
        storage.save_run(run)
    return repair["result_run"]


def rollback(pid: str, rid: str, note: str = "") -> None:
    """Вернуть файлы до правки. Базу возвращаем, только если после правки ничего не запускали."""
    run = storage.load_run(pid, rid)
    repair = run["repair"]
    if not repair or repair["status"] != "applied":
        raise Refused("Эту правку уже откатили или не применяли")
    settings = storage.load_settings(pid)
    for file, text in repair["applied_code"].items():
        path = settings.root / file
        if not path.is_file() or path.read_text(encoding="utf-8") != text:
            raise Refused(f"{file} уже изменили после правки, откатывать автоматически опасно")
    take(pid, "идёт откат")
    try:
        old = storage.run_dir(pid, rid) / "repairs" / str(repair["number"]) / "old"
        for file in repair["applied_code"]:
            shutil.copyfile(old / file, settings.root / file)
        result = repair.get("result_run")
        if result and settings.db_path and storage.list_runs(pid)[0] == result:
            after = storage.load_run(pid, result)
            # После падения база уже возвращена самим запуском.
            if "db_before" in after and not after.get("db_restored"):
                copy_db(saved_db(pid, result), settings.db_path)
                repair["db_rolled_back"] = True
        # Запуск после правки запомнил новые заголовки CSV, а старый код ждёт прежние.
        norm = storage.load_norm(pid)
        norm.headers = repair["old_headers"]
        storage.save_norm(pid, norm)
        repair |= {"status": "rolled_back", "rollback_note": note}
        storage.save_run(run)
    finally:
        release(pid)


# Подробности для страницы запуска


def run_details(pid: str, rid: str) -> dict:
    """Запуск вместе с шагами агента и сырыми числами из его логов."""
    run = storage.load_run(pid, rid)
    run["can_repair"] = why_not_repair(pid, run) if run["status"] in ("failed", "anomaly") else ""
    run["busy"] = busy_with(pid)
    run.pop("code", None)
    if run["repair"]:
        folder = storage.run_dir(pid, rid) / "repairs" / str(run["repair"]["number"])
        run["repair"].pop("applied_code", None)
        run["repair"].pop("old_headers", None)
        run["repair"]["events"] = storage.read_lines(folder / "events.jsonl")
        run["repair"]["calls"] = storage.read_lines(folder / "logs" / "llm_calls.jsonl")
        records = storage.read_lines(folder / "logs" / "incidents.jsonl")
        run["repair"]["result"] = records[-1] if records else None
        hardware = folder / "logs" / "hardware.json"
        run["repair"]["hardware"] = (
            json.loads(hardware.read_text(encoding="utf-8")) if hardware.exists() else None
        )
    return run


def dialog_text(pid: str, rid: str) -> str:
    """Вся переписка с моделью за последнюю починку этого запуска."""
    run = storage.load_run(pid, rid)
    number = (run["repair"] or {}).get("number", 0)
    folder = storage.run_dir(pid, rid) / "repairs" / str(number) / "logs" / "dialogs"
    texts = [path.read_text(encoding="utf-8") for path in sorted(folder.glob("*.md"))]
    if not texts:
        raise storage.NotFound("dialog")
    return "\n\n".join(texts)


def stop_all() -> None:
    for worker in list(_workers.values()):
        worker.terminate()
