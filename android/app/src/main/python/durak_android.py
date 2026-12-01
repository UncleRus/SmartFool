"""Запуск сервера «Умного дурака» внутри Android-приложения.

Java-часть (``ServerService``) распаковывает ``server/`` и ``static/`` из assets
в каталог данных приложения и вызывает :func:`start`.  Дальше работает обычный
uvicorn: тот же код, что и на компьютере, без отдельной «мобильной» версии.

:func:`stop` гасит сервер по кнопке в уведомлении: uvicorn завершает цикл,
закрывает сокет, после чего служба убирает и сам процесс.
"""
from __future__ import annotations

import os
import sys
from typing import Optional

_server = None  # type: Optional[object]


def start(base_dir: str, port: int) -> None:
    """Поднять сервер на всех интерфейсах и работать до остановки."""
    global _server
    base_dir = str(base_dir)
    os.environ["DURAK_BASE_DIR"] = base_dir
    if base_dir not in sys.path:
        sys.path.insert(0, base_dir)

    import uvicorn

    from server.app import app

    config = uvicorn.Config(
        app,
        host="0.0.0.0",
        port=int(port),
        ws_max_size=262144,
        server_header=False,
        log_level="info",
        access_log=False,
        lifespan="off",
    )
    _server = uvicorn.Server(config)
    _server.run()


def stop() -> None:
    """Попросить uvicorn завершиться: закрывает сокет и отпускает порт."""
    global _server
    server = _server
    if server is not None:
        server.should_exit = True
