"""Запуск «Умного дурака» на своём компьютере.

Поднимает локальный сервер и открывает в браузере страницу игры.
Если сервер уже запущен (второй двойной клик по ярлыку) — просто открывает
браузер на работающую игру и выходит.
"""
from __future__ import annotations

import os
import socket
import sys
import threading
import time
import urllib.request
import webbrowser

HOST = os.environ.get("DURAK_HOST", "127.0.0.1")
BASE_PORT = int(os.environ.get("DURAK_PORT", "8777"))
PORT_TRIES = 10
BANNER = "=" * 58


def healthy(port: int, timeout: float = 0.5) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False


def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((HOST, port))
        except OSError:
            return False
    return True


def pick_port() -> int:
    for port in range(BASE_PORT, BASE_PORT + PORT_TRIES):
        if health_of_other(port):
            return -port  # уже работающая игра
        if port_free(port):
            return port
    raise SystemExit(
        f"Не удалось занять порт: {BASE_PORT}..{BASE_PORT + PORT_TRIES - 1} заняты.\n"
        "Закройте лишние программы или задайте другой порт: set DURAK_PORT=9000"
    )


def health_of_other(port: int) -> bool:
    """На этом порту уже отвечает наша игра?"""
    if port_free(port):
        return False
    if not healthy(port):
        return False
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=1.0) as resp:
            body = resp.read(4096).decode("utf-8", "replace")
        return "Умный дурак" in body
    except Exception:
        return False


def open_browser(url: str) -> None:
    try:
        webbrowser.open(url)
    except Exception as exc:  # noqa: BLE001
        print(f"Не удалось открыть браузер автоматически ({exc}).")
        print(f"Откройте вручную: {url}")


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    port = pick_port()
    if port < 0:
        url = f"http://{HOST}:{-port}/"
        print(f"Игра уже запущена: {url}")
        open_browser(url)
        return 0

    url = f"http://{HOST}:{port}/"
    print(BANNER)
    print("  Умный дурак — локальный сервер игры")
    print(BANNER)
    print(f"  Адрес: {url}")
    print("  Чтобы играть по сети, запустите с DURAK_HOST=0.0.0.0 и")
    print("  откройте этот адрес с других устройств.")
    print()
    print("  Не закрывайте это окно, пока играете.")
    print("  Закрыли окно — игра остановилась.")
    print(BANNER)
    print()

    import uvicorn

    from server.app import app

    config = uvicorn.Config(
        app,
        host=HOST,
        port=port,
        log_level="warning",
        access_log=False,
        ws_max_size=262144,
        server_header=False,
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="durak-server", daemon=True)
    thread.start()

    deadline = time.time() + 20.0
    while time.time() < deadline:
        if healthy(port):
            break
        if not thread.is_alive():
            print("Сервер не запустился. Подробности выше.")
            return 1
        time.sleep(0.1)
    else:
        print("Сервер не ответил за 20 секунд. Подробности выше.")
        return 1

    print(f"  Готово. Открываю {url}")
    open_browser(url)

    try:
        while thread.is_alive():
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\nОстанавливаю сервер…")
        server.should_exit = True
        thread.join(timeout=5)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
