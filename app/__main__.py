"""Запуск приложения: python -m app

По умолчанию http://127.0.0.1:8765, другой порт: python -m app --port 9000
Простой агент для сравнения: python -m app --agent agent.simple
Так же подключается любой другой модуль, в нём нужны solve(...) и NUM_CTX.
"""

import argparse
import os
import webbrowser

from app import engine
from app.server import Handler, Server


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--agent", default="agent.orchestrator")
    parser.add_argument("--no-browser", action="store_true", help="не открывать страницу")
    args = parser.parse_args()
    os.environ["PIPELINE_AGENT"] = args.agent
    try:
        server = Server(("127.0.0.1", args.port), Handler)
    except OSError:
        raise SystemExit(
            f"Порт {args.port} занят. Возможно, приложение уже открыто: "
            f"http://127.0.0.1:{args.port}\nДругой порт: python -m app --port {args.port + 1}"
        ) from None
    engine.recover()
    address = f"http://127.0.0.1:{args.port}"
    print(f"Приложение открыто: {address}\nОстановить: Ctrl+C", flush=True)
    if not args.no_browser:
        webbrowser.open(address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Остановлено")
    finally:
        engine.stop_all()


if __name__ == "__main__":
    main()
