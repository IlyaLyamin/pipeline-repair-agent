"""Запуск приложения: pipeline-repair или python -m pipeline_repair

По умолчанию http://127.0.0.1:8765, другой порт: pipeline-repair --port 9000
Сломать пример магазина: pipeline-repair example rename
Агент по умолчанию основной, простой для сравнения: --agent pipeline_repair.agent.simple
Так же подключается любой ваш модуль, в нём нужны solve(...) и NUM_CTX.
"""

import argparse
import os
import sys
import webbrowser

from pipeline_repair import __version__
from pipeline_repair.app import engine, examples, scheduler, storage
from pipeline_repair.app.server import Handler, Server


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="pipeline-repair", description="Локальный агент, который чинит упавшие пайплайны."
    )
    parser.add_argument("--port", type=int, default=8765, help="порт приложения, обычно 8765")
    parser.add_argument(
        "--agent", default="pipeline_repair.agent.orchestrator", help="модуль агента"
    )
    parser.add_argument("--no-browser", action="store_true", help="не открывать страницу")
    parser.add_argument("--version", action="version", version=f"pipeline-repair {__version__}")
    commands = parser.add_subparsers(dest="command")
    example = commands.add_parser("example", help="сломать данные примера или вернуть их")
    example.add_argument("action", choices=list(examples.ACTIONS))
    args = parser.parse_args()
    if args.command == "example":
        examples.change(args.action)
        print("Готово:", args.action)
        return
    serve(args.port, args.agent, not args.no_browser)


def serve(port: int, agent: str, browser: bool) -> None:
    os.environ["PIPELINE_AGENT"] = agent
    try:
        server = Server(("127.0.0.1", port), Handler)
    except OSError:
        sys.exit(
            f"Порт {port} занят. Возможно, приложение уже открыто: "
            f"http://127.0.0.1:{port}\nДругой порт: pipeline-repair --port {port + 1}"
        )
    engine.recover()
    scheduler.start()
    address = f"http://127.0.0.1:{port}"
    print(f"Приложение открыто: {address}\nНастройки и история: {storage.DATA}")
    print("Остановить: Ctrl+C", flush=True)
    if browser:
        webbrowser.open(address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Остановлено")
    finally:
        engine.stop_all()


if __name__ == "__main__":
    main()
