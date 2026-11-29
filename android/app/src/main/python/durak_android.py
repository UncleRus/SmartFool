"""Запуск сервера «Умного дурака» внутри Android-приложения.

Java-часть (MainActivity) распаковывает ``server/`` и ``static/`` из assets в
каталог данных приложения и вызывает :func:`start`.  Дальше работает обычный
uvicorn: тот же код, что и на компьютере, без отдельной «мобильной» версии.
"""
from __future__ import annotations

import os
import sys


def start(base_dir: str, port: int) -> None:
    """Поднять сервер на всех интерфейсах и работать до остановки процесса."""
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
    uvicorn.Server(config).run()
