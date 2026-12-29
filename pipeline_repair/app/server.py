"""Веб-сервер приложения на стандартной библиотеке: ставить ничего не нужно.

Слушает только этот компьютер. Приложение запускает скрипты, поэтому запросы с чужих сайтов
отклоняем: проверяем Host и Origin.
"""

import ast
import json
import re
import subprocess
import sys
import traceback
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from pydantic import ValidationError

from pipeline_repair.app import engine, metrics, models, scheduler, storage
from pipeline_repair.profiler.database import DatabaseError, read_stats
from pipeline_repair.sandbox.project import (
    ProjectError,
    find_full_paths,
    find_outside,
    find_python,
    has_pytest,
    list_files,
)
from pipeline_repair.sandbox.settings import PipelineSettings

STATIC = Path(__file__).resolve().parent / "static"
TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
}
ROUTES = []


def route(method: str, pattern: str):
    def save(function):
        ROUTES.append((method, re.compile(pattern), function))
        return function

    return save


# Обзор и модели


def short(run: dict) -> dict:
    """Запуск для списков: без логов и таблиц."""
    repair = run["repair"]
    keys = ("id", "started", "ms", "status", "stage", "trigger", "parent", "accepted")
    return {
        **{key: run.get(key) for key in keys},
        "tasks": [{k: t[k] for k in ("file", "status", "ms")} for t in run["tasks"]],
        "anomalies": sum(not row["ok"] for row in run["checks"]),
        "repair": repair and {"status": repair["status"], "model": repair["model"]["title"]},
    }


@route("GET", r"/api/pipelines")
def pipelines(query: dict, body: dict) -> object:
    result = []
    for pid in storage.list_pipelines():
        settings, runs = storage.load_settings(pid), storage.list_runs(pid)
        result.append(
            {
                "id": pid,
                "name": settings.name,
                "folder": settings.folder,
                "busy": engine.busy_with(pid),
                "last": short(storage.load_run(pid, runs[0])) if runs else None,
            }
        )
    return result


@route("GET", r"/api/models")
def model_list(query: dict, body: dict) -> object:
    return models.with_status()


@route("PUT", r"/api/models")
def model_save(query: dict, body: dict) -> object:
    models.save([models.Model.model_validate(model) for model in body["models"]])
    return models.with_status()


# Настройка пайплайна


@route("GET", r"/api/inspect")
def inspect(query: dict, body: dict) -> object:
    """Что есть в папке: скрипты, базы и тесты, чтобы человеку не вводить это руками."""
    folder = Path(query.get("folder", "").strip().strip('"'))
    if not folder.is_absolute() or not folder.is_dir():
        raise engine.Refused("Такой папки нет. Нужен полный путь, например C:\\work\\scripts")
    scripts = list_files(folder, (".py",))
    if len(scripts) > 300:
        raise engine.Refused("В папке больше 300 скриптов. Выберите папку конкретного пайплайна.")
    tests = [f for f in scripts if re.search(r"(^|/)(tests?/|test_|conftest)", f)]
    folders = sorted({f.split("/")[0] for f in tests if "/" in f})
    return {
        "folder": str(folder),
        "name": folder.name,
        "scripts": [
            {"file": f, "title": first_line(folder / f)}
            for f in scripts
            if f not in tests and not f.endswith("__init__.py")
        ],
        "sql": list_files(folder, (".sql",)),
        "databases": list_files(folder, (".duckdb", ".db", ".ddb")),
        "tests": folders or tests[:1],
        "python": find_python(folder),
    }


def first_line(path: Path) -> str:
    """Первая строка описания скрипта: готовое название для задачи."""
    try:
        text = ast.get_docstring(ast.parse(path.read_text(encoding="utf-8"))) or ""
    except (SyntaxError, ValueError):
        return ""
    return text.split("\n")[0].strip().rstrip(".")[:60]


@route("POST", r"/api/pick")
def pick(query: dict, body: dict) -> object:
    """Системное окно выбора: страница сама не может узнать полный путь к папке."""
    kind = "askopenfilename" if body.get("kind") == "file" else "askdirectory"
    code = (
        "import sys, tkinter, tkinter.filedialog as d\n"
        "root = tkinter.Tk(); root.withdraw(); root.attributes('-topmost', True)\n"
        f"sys.stdout.buffer.write(d.{kind}(parent=root).encode())"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, check=False)
    return {"path": result.stdout.decode("utf-8", "replace")}


@route("POST", r"/api/pipelines")
def create(query: dict, body: dict) -> object:
    settings = check_settings(body)
    pid = storage.new_pipeline_id(settings.root.name)
    storage.save_settings(pid, settings)
    scheduler.check(pid)
    return {"id": pid}


@route("POST", r"/api/examples")
def examples(query: dict, body: dict) -> object:
    from pipeline_repair.app.examples import prepare

    return {"added": prepare()}


@route("PUT", r"/api/pipelines/([\w-]+)/settings")
def save_settings(query: dict, body: dict, pid: str) -> object:
    storage.load_settings(pid)
    if engine.busy_with(pid):
        raise engine.Refused(f"Подождите: {engine.busy_with(pid)}")
    settings = check_settings(body)
    storage.save_settings(pid, settings)
    scheduler.check(pid)  # сразу посчитать новый срок
    return {}


@route("PUT", r"/api/pipelines/([\w-]+)/model")
def choose_model(query: dict, body: dict, pid: str) -> object:
    settings = storage.load_settings(pid)
    settings.agent.model = models.find(body["model"]).key
    storage.save_settings(pid, settings)
    return {}


def check_settings(body: dict) -> PipelineSettings:
    settings = PipelineSettings.model_validate(body)
    if not settings.root.is_absolute() or not settings.root.is_dir():
        raise engine.Refused(f"Папки нет: {settings.folder}")
    root = settings.root.resolve()
    for file in [*settings.files, *settings.editable]:
        path = (root / file).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise engine.Refused(f"Файла нет в папке пайплайна: {file}")
    if settings.tests and not (root / settings.tests).exists():
        raise engine.Refused(f"Тестов по этому пути нет: {settings.tests}")
    if settings.python and not Path(settings.python).is_file():
        raise engine.Refused(f"Python по этому пути нет: {settings.python}")
    if settings.tests and not has_pytest(settings.python):
        # Иначе «No module named pytest» выглядит как поломка, и агент станет чинить исправный код.
        python = settings.python or sys.executable
        raise engine.Refused(
            f"В этом Python нет pytest, а тесты указаны: {python}. "
            "Установите pytest в окружение проекта или очистите поле «Тесты pytest»."
        )
    inside = {f for f in settings.editable if settings.tests and is_test(f, settings.tests)}
    if inside:
        raise engine.Refused(f"Тесты агенту менять нельзя: {', '.join(sorted(inside))}")
    models.find(settings.agent.model)
    return settings


def is_test(file: str, tests: str) -> bool:
    tests = tests.replace("\\", "/").strip("/")
    return file == tests or file.startswith(f"{tests}/")


def warnings(settings: PipelineSettings) -> list[str]:
    found = []
    full = find_full_paths(settings)
    if full == ["PIPELINE_DB"]:
        found.append(
            "База лежит вне папки, а скрипты не читают переменную PIPELINE_DB. Запускать их можно, "
            "но агент проверить правку на копии не сможет."
        )
    elif full:
        found.append(
            f"Полный путь записан в {', '.join(full)}. Запускать можно, но агент проверить правку "
            "на копии не сможет. Сделайте путь относительным."
        )
    outside = find_outside(settings)
    if outside:
        found.append(
            f"Скрипты используют {', '.join(outside)}. Агент проверяет правку настоящим запуском, "
            "а копируются только папка и база DuckDB. Если скрипт пишет во внешнюю базу, облако "
            "или API, проверка изменит настоящие данные. Не запускайте агента на таком пайплайне."
        )
    if not settings.tests and not (settings.db and settings.stats.enabled):
        found.append("Нет ни тестов, ни статистики: проверка увидит только, что скрипт не упал.")
    return found


@route("GET", r"/api/pipelines/([\w-]+)")
def pipeline(query: dict, body: dict, pid: str) -> object:
    settings, norm = storage.load_settings(pid), storage.load_norm(pid)
    planned = scheduler.read(pid) if settings.schedule.kind != "off" else {}
    runs = [short(storage.load_run(pid, rid)) for rid in storage.list_runs(pid)[:100]]
    latest: dict[str, dict] = {}
    for run in runs:
        for task in run["tasks"]:
            if task["status"] not in ("skipped", "waiting"):
                latest.setdefault(task["file"], {"run": run["id"], "result": run["status"], **task})
    return {
        "id": pid,
        "settings": settings.model_dump(),
        "norm": {"saved": norm.saved, "tables": list(norm.stats)},
        "runs": runs,
        "latest": latest,
        "busy": engine.busy_with(pid),
        "schedule": {"next": planned.get("next"), "note": planned.get("note", "")},
        "warnings": warnings(settings) if settings.root.is_dir() else ["Папки больше нет."],
    }


@route("DELETE", r"/api/pipelines/([\w-]+)")
def forget(query: dict, body: dict, pid: str) -> object:
    storage.load_settings(pid)
    if engine.busy_with(pid):
        raise engine.Refused(f"Подождите: {engine.busy_with(pid)}")
    storage.forget_pipeline(pid)
    return {}


@route("GET", r"/api/pipelines/([\w-]+)/database")
def database(query: dict, body: dict, pid: str) -> object:
    """Статистика базы сейчас и норма. db в запросе: путь из ещё не сохранённых настроек."""
    settings = storage.load_settings(pid)
    if "db" in query:
        settings.db = query["db"].strip().strip('"')
    norm = storage.load_norm(pid)
    result = {"norm": norm.stats, "saved": norm.saved, "current": None, "error": ""}
    if not settings.db_path:
        result["error"] = "Путь к базе не задан."
    elif engine.busy_with(pid):
        result["error"] = "Идёт запуск, база занята."
    else:
        try:
            result["current"] = read_stats(settings.db_path)
        except DatabaseError as error:
            result["error"] = str(error)
    return result


@route("GET", r"/api/pipelines/([\w-]+)/file")
def file_text(query: dict, body: dict, pid: str) -> object:
    settings = storage.load_settings(pid)
    name = query.get("name", "")
    if name not in {*settings.files, *settings.editable}:
        raise storage.NotFound(name)
    return {"text": (settings.root / name).read_text(encoding="utf-8", errors="replace")}


@route("POST", r"/api/pipelines/([\w-]+)/norm")
def norm(query: dict, body: dict, pid: str) -> object:
    engine.accept_norm(pid)
    return {}


# Запуски и починка


@route("POST", r"/api/pipelines/([\w-]+)/run")
def run(query: dict, body: dict, pid: str) -> object:
    return {"id": engine.start_run(pid, body.get("files"))}


@route("GET", r"/api/pipelines/([\w-]+)/runs/([\w-]+)")
def run_page(query: dict, body: dict, pid: str, rid: str) -> object:
    details = engine.run_details(pid, rid)
    if details["repair"]:
        details["repair"]["metrics"] = metrics.of_repair(details["repair"])
    return details


@route("GET", r"/api/pipelines/([\w-]+)/runs/([\w-]+)/dialog")
def dialog(query: dict, body: dict, pid: str, rid: str) -> object:
    return {"text": engine.dialog_text(pid, rid)}


@route("POST", r"/api/pipelines/([\w-]+)/runs/([\w-]+)/(repair|cancel|apply|reject|rollback)")
def act(query: dict, body: dict, pid: str, rid: str, action: str) -> object:
    if action == "repair":
        engine.start_repair(pid, rid, body.get("model") or storage.load_settings(pid).agent.model)
    elif action == "apply":
        return {"id": engine.apply(pid, rid)}
    else:
        {"cancel": engine.cancel_repair, "reject": engine.reject, "rollback": engine.rollback}[
            action
        ](pid, rid)
    return {}


# Статистика


@route("GET", r"/api/stats")
def stats(query: dict, body: dict) -> object:
    return metrics.of_app(query.get("pipeline"))


@route("GET", r"/api/experiments")
def experiments(query: dict, body: dict) -> object:
    return metrics.list_experiments()


@route("GET", r"/api/experiments/([\w-]+)/(dev|test)")
def experiment(query: dict, body: dict, name: str, kind: str) -> object:
    return metrics.of_experiment(name, kind)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def handle_any(self) -> None:
        port = self.server.server_address[1]
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        origin = self.headers.get("Origin")
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(min(length, 5_000_000))
        if self.headers.get("Host") not in hosts or (
            origin and origin not in {f"http://{host}" for host in hosts}
        ):
            self.send(HTTPStatus.FORBIDDEN, {"error": "Запрос с чужого адреса"})
            return
        address = urlsplit(self.path)
        path = unquote(address.path)
        if not path.startswith("/api/"):
            self.send_static(path)
            return
        query = {key: values[0] for key, values in parse_qs(address.query, True).items()}
        for method, pattern, function in ROUTES:
            match = pattern.fullmatch(path)
            if match and method == self.command:
                self.send(*self.answer(function, query, raw, match.groups()))
                return
        self.send(HTTPStatus.NOT_FOUND, {"error": "Такого адреса нет"})

    do_GET = do_POST = do_PUT = do_DELETE = handle_any

    @staticmethod
    def answer(function, query: dict, raw: bytes, args: tuple) -> tuple[HTTPStatus, object]:
        try:
            return HTTPStatus.OK, function(query, json.loads(raw or b"{}"), *args)
        except storage.NotFound:
            return HTTPStatus.NOT_FOUND, {"error": "Не найдено"}
        except ValidationError as error:
            first = error.errors()[0]
            place = " → ".join(str(part) for part in first["loc"])
            return HTTPStatus.BAD_REQUEST, {"error": f"Проверьте поле {place}: {first['msg']}"}
        except (engine.Refused, ProjectError, ValueError) as error:
            return HTTPStatus.CONFLICT, {"error": str(error)}
        except Exception as error:  # noqa: BLE001
            traceback.print_exc()
            return HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"Ошибка приложения: {error}"}

    def send_static(self, path: str) -> None:
        file = (STATIC / (path.lstrip("/") or "index.html")).resolve()
        if not file.is_relative_to(STATIC) or not file.is_file() or file.suffix not in TYPES:
            self.send(HTTPStatus.NOT_FOUND, {"error": "Такого файла нет"})
            return
        self.send_bytes(HTTPStatus.OK, file.read_bytes(), TYPES[file.suffix])

    def send(self, status: HTTPStatus, value: object) -> None:
        body = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_bytes(status, body, "application/json; charset=utf-8")

    def send_bytes(self, status: HTTPStatus, body: bytes, kind: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        """Обычные запросы не печатаем: страница спрашивает состояние каждую секунду."""


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # На Windows иначе второй экземпляр молча занял бы тот же порт.
    allow_reuse_address = False

    def handle_error(self, request, client_address) -> None:
        if not isinstance(sys.exception(), ConnectionError):
            super().handle_error(request, client_address)
