"""Ограничения, валидация входных данных и защита WebSocket.

Здесь собрано всё, что защищает сервер от вредного или просто небрежного
ввода: пределы размеров, проверка значений настроек, лимиты частоты запросов
и белый список Origin для WebSocket (защита от cross-site WebSocket hijacking).

Правило модуля: ни одно значение из сети не попадает в игру без проверки.
"""
from __future__ import annotations

import ipaddress
import math
import os
import socket
import time
from collections import deque
from urllib.parse import urlsplit

from .engine import GameError

# ---------------------------------------------------------------- пределы ---
MAX_SEATS = 8                 # мест за столом
MAX_ROOMS = 200               # одновременно живых столов на сервере
ROOM_ID_BYTES = 6             # код стола: 12 hex-символов (48 бит)
MAX_NAME = 24                 # длина имени игрока
MAX_ROOM_NAME = 60            # длина названия стола
MAX_CHAT_LEN = 300            # длина сообщения чата
MAX_CHAT_HISTORY = 200        # сколько сообщений чата хранит комната
MAX_ROUNDS = 100              # конов в партии
MAX_DECKS = 6                 # колод в игре
ALLOWED_DECK_SIZES = (36, 52)
MIN_MULTIPLIER, MAX_MULTIPLIER = 1, 10
MIN_PRICE, MAX_PRICE = 0.01, 1000.0
# Задержка бота — настройка сервера. Клиент может её только попросить,
# сервер зажимает значение в допустимый коридор (нижняя граница гасит
# busy-loop: при 0 драйвер ботов крутился бы без пауз).
MIN_BOT_DELAY = float(os.environ.get("DURAK_MIN_BOT_DELAY", "0.6"))
MAX_BOT_DELAY = 10.0

# лимиты частоты: (сколько раз, за сколько секунд)
LIMIT_JOIN = (60, 10.0)
LIMIT_CREATE = (5, 60.0)
LIMIT_CHAT = (5, 3.0)
LIMIT_ACTION = (60, 10.0)
# Множитель для тестов и локальных прогонов без задержек (DURAK_RATE_SCALE=100).
RATE_SCALE = max(1.0, float(os.environ.get("DURAK_RATE_SCALE", "1")))

_SETTING_KEYS = ("deck_size", "num_decks", "num_rounds", "multiplier", "price", "bot_delay",
                 "throw_mode", "bot_level")
THROW_MODES = ("circle", "priority")
BOT_LEVELS = ("easy", "normal", "hard")
DEFAULT_BOT_LEVEL = "normal"


# ------------------------------------------------------------------ текст ---
def clean_text(value, limit: int, *, default: str = "") -> str:
    """Убирает управляющие символы, лишние пробелы и обрезает до ``limit``."""
    text = " ".join(str(value if value is not None else "").split())
    text = "".join(ch for ch in text if ch.isprintable())
    text = text[:limit]
    return text or default


# -------------------------------------------------------------- настройки ---
def _as_int(raw, key: str, lo: int, hi: int) -> int:
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError, OverflowError):
        raise GameError(f"Недопустимое значение настройки «{key}»")
    if not (lo <= value <= hi):
        raise GameError(f"Настройка «{key}» должна быть в пределах {lo}…{hi}")
    return value


def _as_float(raw, key: str, lo: float, hi: float) -> float:
    try:
        value = float(str(raw).strip())
    except (TypeError, ValueError, OverflowError):
        raise GameError(f"Недопустимое значение настройки «{key}»")
    if not math.isfinite(value):
        raise GameError(f"Настройка «{key}» должна быть конечным числом")
    if not (lo <= value <= hi):
        raise GameError(f"Настройка «{key}» должна быть в пределах {lo}…{hi}")
    return value


def clean_settings(raw, current: dict) -> dict:
    """Проверить присланные настройки и вернуть новое значение ``current``.

    Неизвестные ключи игнорируются, недопустимые значения — отвергаются с
    понятной ошибкой (а не падением внутри движка).
    """
    if not isinstance(raw, dict):
        return dict(current)
    result = dict(current)
    for key in _SETTING_KEYS:
        if key not in raw or raw[key] is None:
            continue
        value = raw[key]
        if key == "deck_size":
            value = _as_int(value, key, min(ALLOWED_DECK_SIZES), max(ALLOWED_DECK_SIZES))
            if value not in ALLOWED_DECK_SIZES:
                raise GameError("Колода бывает 36 или 52 карты")
        elif key == "num_decks":
            value = _as_int(value, key, 1, MAX_DECKS)
        elif key == "num_rounds":
            value = _as_int(value, key, 1, MAX_ROUNDS)
        elif key == "multiplier":
            value = _as_int(value, key, MIN_MULTIPLIER, MAX_MULTIPLIER)
        elif key == "price":
            value = _as_float(value, key, MIN_PRICE, MAX_PRICE)
        elif key == "throw_mode":
            if value not in THROW_MODES:
                raise GameError("Режим подкидывания бывает «по кругу» или «с приоритетом заходящего»")
        elif key == "bot_level":
            value = str(value if value is not None else "").strip().lower()
            if value not in BOT_LEVELS:
                raise GameError("Сложность бота бывает «простак», «обычный» или «хитрец»")
        elif key == "bot_delay":
            # задержку бота не отвергаем, а зажимаем: слишком маленькая
            # превращает драйвер ботов в busy-loop, слишком большая — тормозит игру
            try:
                value = float(str(value).strip())
            except (TypeError, ValueError, OverflowError):
                raise GameError("Недопустимое значение настройки «bot_delay»")
            if not math.isfinite(value):
                value = MIN_BOT_DELAY
            value = min(max(value, MIN_BOT_DELAY), MAX_BOT_DELAY)
        result[key] = value
    return result


# ------------------------------------------------------- лимиты частоты ---
class RateLimiter:
    """Скользящее окно в памяти процесса: ключ -> список отметок времени."""

    def __init__(self, max_keys: int = 4096) -> None:
        self._hits: dict[str, deque[float]] = {}
        self._max_keys = max_keys

    def allow(self, key: str, limit: tuple[int, float]) -> bool:
        count, window = limit
        count = max(1, int(count * RATE_SCALE))
        now = time.monotonic()
        hits = self._hits.setdefault(key, deque())
        while hits and now - hits[0] > window:
            hits.popleft()
        if len(hits) >= count:
            return False
        hits.append(now)
        if len(self._hits) > self._max_keys:
            self._sweep(now)
        return True

    def _sweep(self, now: float) -> None:
        for key in [k for k, v in self._hits.items() if not v]:
            del self._hits[key]


# --------------------------------------------------------------- Origin ----
_extra_origins: set[str] | None = None
_local_hosts: set[str] | None = None


def extra_origins() -> set[str]:
    """Дополнительные разрешённые Origin из ``DURAK_ALLOWED_ORIGINS``."""
    global _extra_origins
    if _extra_origins is None:
        _extra_origins = {
            item.strip().rstrip("/").lower()
            for item in os.environ.get("DURAK_ALLOWED_ORIGINS", "").split(",")
            if item.strip()
        }
    return _extra_origins


def local_hosts() -> set[str]:
    """Имена хостов, которые считаются «своими» для этого сервера.

    Сюда входят localhost/127.0.0.1/::1 и адреса сетевых интерфейсов машины:
    браузер игрока обращается к серверу по тому же адресу, поэтому его Origin
    попадёт в этот список, а чужой сайт — нет (в этом и смысл проверки).
    """
    global _local_hosts
    if _local_hosts is None:
        hosts = {"localhost", "127.0.0.1", "::1"}
        try:
            for info in socket.getaddrinfo(socket.gethostname(), None):
                addr = str(info[4][0]).split("%")[0]
                if addr:
                    hosts.add(addr)
        except OSError:
            pass
        try:  # адрес основного интерфейса (пакет никуда не отправляется)
            probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                probe.connect(("8.8.8.8", 80))
                hosts.add(probe.getsockname()[0])
            finally:
                probe.close()
        except OSError:
            pass
        _local_hosts = hosts
    return _local_hosts


def origin_allowed(origin: str | None, host_header: str | None = None) -> bool:
    """Разрешён ли Origin этого WebSocket-рукопожатия.

    Отсутствие Origin — не браузерный клиент (наши тесты, curl), пропускаем:
    подделать Origin браузерная страница не может, поэтому именно его наличие
    и проверяется. Чужой Origin отвергается — это и есть защита от CSWSH.
    """
    if not origin:
        return True
    origin = origin.strip().lower()
    if origin in extra_origins():
        return True
    parts = urlsplit(origin)
    if parts.scheme not in ("http", "https"):
        return False
    host = parts.hostname or ""
    if host in local_hosts():
        return True
    # Игра по локальной сети и с телефона-хоста: клиенты заходят по адресу
    # вида 192.168.x.x, и этот адрес может принадлежать другому устройству
    # (или быть адресом хотспота, которого нет среди интерфейсов хоста).
    # Сайт из интернета такой Origin подделать не может.
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private or ip.is_link_local


def origin_hint() -> str:
    """Подсказка для журнала сервера при отклонённом рукопожатии."""
    hosts = ", ".join(sorted(local_hosts()))
    return (
        "Если игра открывается по доменному имени или через прокси, "
        f"добавьте его в DURAK_ALLOWED_ORIGINS. Свои адреса: {hosts}"
    )
