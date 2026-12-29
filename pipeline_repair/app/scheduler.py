"""Запуск пайплайнов по времени. Работает, пока открыто приложение.

Раз в пару секунд смотрим, у какого пайплайна подошёл срок, и запускаем его так же, как кнопкой.
Время следующего запуска лежит в app_data/pipelines/<id>/schedule.json. Пропущенные запуски не
догоняем: после закрытого приложения или сна компьютера ждём следующего срока.
"""

import threading
import traceback
from datetime import datetime, time, timedelta

from pipeline_repair.app import engine, storage
from pipeline_repair.sandbox.project import ProjectError
from pipeline_repair.sandbox.settings import Schedule

STEP = 2  # секунд между проверками
LATE = timedelta(seconds=90)  # опоздали сильнее: приложение было закрыто или компьютер спал
KEEP = 1000  # старше этого числа запусков удаляем удачные запуски по расписанию


def next_time(rule: Schedule, after: datetime) -> datetime:
    if rule.kind == "interval":
        return after + timedelta(minutes=rule.minutes)
    clock = time.fromisoformat(rule.time)
    days = (after.date() + timedelta(days=n) for n in range(8))
    moments = (datetime.combine(day, clock) for day in days if day.weekday() in rule.days)
    return next(moment for moment in moments if moment > after)


def read(pid: str) -> dict:
    try:
        return storage.read_json(storage.pipeline_dir(pid) / "schedule.json")
    except storage.NotFound:
        return {}


def check(pid: str, now: datetime | None = None) -> None:
    """Обновить срок одного пайплайна и запустить его, если пора."""
    now = now or datetime.now()
    # Под замком: пайплайн не удалят и настройки не сменят посреди проверки.
    with storage.LOCK:
        rule, state = storage.load_settings(pid).schedule, read(pid)
        path = storage.pipeline_dir(pid) / "schedule.json"
        if rule.kind == "off":
            path.unlink(missing_ok=True)
            return
        if state.get("rule") != rule.model_dump():
            state = {"rule": rule.model_dump(), "next": write(next_time(rule, now)), "note": ""}
            storage.write_json(path, state)
            return
        due = datetime.fromisoformat(state["next"])
        if now < due:
            return
        late = now - due > LATE
        # Срок двигаем до запуска: если приложение упадёт, второй раз не запустим.
        state["next"] = write(next_time(rule, now if late or rule.kind == "daily" else due))
        reason = "приложение было закрыто или компьютер спал" if late else engine.why_wait(pid)
        state["note"] = skipped(due, reason) if reason else ""
        storage.write_json(path, state)
        if reason:
            return
        try:
            engine.start_run(pid, trigger="schedule")
        except (engine.Refused, ProjectError, OSError) as error:
            state["note"] = skipped(due, str(error))
            storage.write_json(path, state)
        clean(pid)


def write(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


def skipped(due: datetime, reason: str) -> str:
    return f"Запуск {due:%d.%m в %H:%M} пропущен: {reason}"


def clean(pid: str) -> None:
    """Частое расписание за месяцы накопило бы тысячи одинаковых удачных запусков."""
    for rid in storage.list_runs(pid)[KEEP:]:
        run = storage.load_run(pid, rid)
        if run["trigger"] == "schedule" and run["status"] == "ok":
            storage.forget_run(pid, rid)


def loop(stop: threading.Event) -> None:
    while not stop.wait(STEP):
        for pid in storage.list_pipelines():
            try:
                check(pid)
            except storage.NotFound:
                pass  # пайплайн убрали между списком и проверкой
            except Exception:  # noqa: BLE001
                traceback.print_exc()  # ошибка одного пайплайна не должна остановить остальные


def start() -> threading.Event:
    """Запустить планировщик. Чтобы остановить, вызовите set() у результата."""
    stop = threading.Event()
    threading.Thread(target=loop, args=(stop,), daemon=True).start()
    return stop
