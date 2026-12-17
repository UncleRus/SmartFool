"""Регрессионные проверки защиты «Умного дурака» (после аудита уязвимостей).

Каждая проверка соответствует находке аудита. Скрипт поднимает приложение
внутри процесса (fastapi.testclient) и пытается воспроизвести старые атаки —
после исправлений они должны упираться в отказ.

Запуск:  PYTHONPATH=. ./.venv/bin/python tools/sec_test.py
"""
from __future__ import annotations

import inspect
import os
import sys

# Боты в тестах должны ходить быстро; читается при импорте server.security.
os.environ.setdefault("DURAK_MIN_BOT_DELAY", "0.01")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from starlette.testclient import TestClient  # noqa: E402

from server import rooms as rooms_mod  # noqa: E402
from server import security  # noqa: E402
from server.app import app, manager  # noqa: E402

FAILED: list[str] = []


def check(name: str, ok: bool, extra: str = "") -> None:
    print(("ok   " if ok else "FAIL ") + name + (f" — {extra}" if extra else ""))
    if not ok:
        FAILED.append(name)


def until(ws, kind: str, limit: int = 300) -> dict:
    """Читать сообщения, пока не придёт нужное (или не кончится лимит)."""
    for _ in range(limit):
        msg = ws.receive_json()
        if msg.get("type") == kind:
            return msg
    raise AssertionError(f"не дождались сообщения {kind!r}")


def error_of(ws, limit: int = 300) -> str:
    return until(ws, "error", limit).get("message", "")


client = TestClient(app)


def connect(origin: str | None = None):
    headers = {"origin": origin} if origin else {}
    return client.websocket_connect("/ws", headers=headers)


def accepted(origin: str | None) -> bool:
    """True, если рукопожатие с таким Origin принято (отвечает на ping)."""
    try:
        with connect(origin) as ws:
            ws.send_json({"type": "ping"})
            return ws.receive_json().get("type") == "pong"
    except Exception:  # noqa: BLE001 - отказ приходит как разрыв рукопожатия
        return False


# ---------------------------------------------------------------- Origin ---
check("FIND-001: чужой Origin отклонён", not accepted("http://evil.example"))
check("FIND-001: чужой Origin с портом отклонён", not accepted("https://attacker.tld:8443"))
check("FIND-001: Origin file:// отклонён", not accepted("null"))
check("FIND-001: свой Origin (127.0.0.1) принят", accepted("http://127.0.0.1:8000"))
check("FIND-001: own localhost принят", accepted("http://localhost:8000"))
check("FIND-001: отсутствие Origin (не браузер) принято", accepted(None))

# ------------------------------------------------------- стол и настройки ---
with connect("http://127.0.0.1:8000") as host:
    host.send_json({
        "type": "create_room",
        "name": "А" * 100000,           # FIND-007: длинное имя
        "room_name": "И" * 100000,      # FIND-007: длинное название
        "settings": {"deck_size": 36, "num_decks": 1, "num_rounds": 2,
                     "multiplier": 2, "bot_delay": 0},
    })
    welcome = until(host, "welcome")
    room_id = welcome["room"]
    room = manager.get(room_id)
    host_sid = welcome["sid"]
    check("FIND-003: код стола удлинён (12 hex)", len(room_id) == 12 and all(c in "0123456789abcdef" for c in room_id),
          room_id)
    # дефолты проверяем до set_settings ниже: цена по умолчанию 10, режим — приоритет
    check("дефолты партии: приоритет заходящего и цена 10",
          room.settings["throw_mode"] == "priority" and room.settings["price"] == 10.0,
          f'{room.settings["throw_mode"]}/{room.settings["price"]}')
    check("FIND-007: имя игрока обрезано", len(room.seats[0].name) <= security.MAX_NAME,
          f"{len(room.seats[0].name)} симв.")
    check("FIND-007: название стола обрезано", len(room.name) <= security.MAX_ROOM_NAME,
          f"{len(room.name)} симв.")
    check("FIND-002: bot_delay зажат снизу",
          0 < room.settings["bot_delay"] <= security.MAX_BOT_DELAY and
          room.settings["bot_delay"] >= security.MIN_BOT_DELAY,
          room.settings["bot_delay"])

    # FIND-005: настройки без валидации
    for bad, key in (({"price": 1e400}, "price"), ({"deck_size": "abc"}, "deck_size"),
                     ({"num_decks": 200}, "num_decks"), ({"num_rounds": 10 ** 9}, "num_rounds"),
                     ({"multiplier": 0}, "multiplier"), ({"price": float("nan")}, "price")):
        host.send_json({"type": "set_settings", "settings": bad})
        message = error_of(host)
        check(f"FIND-005: {key} отвергнут", bool(message) and "Ошибка сервера" not in message, message)
    host.send_json({"type": "set_settings", "settings": {"num_rounds": 2, "price": 1.0}})
    until(host, "room")
    check("FIND-005: настройки остались валидными",
          room.settings["deck_size"] in (36, 52) and room.settings["price"] == 1.0,
          f'{room.settings["deck_size"]}/{room.settings["price"]}')

    # сложность ботов: настройка стола и уровень конкретного бота
    from server.ai import BOT_LEVELS
    host.send_json({"type": "add_bot"})
    until(host, "room")
    bot_sid = next(s["sid"] for s in room.room_json()["room"]["players"] if s["is_bot"])
    host.send_json({"type": "set_bot_level", "sid": bot_sid, "level": "hard"})
    until(host, "room")
    host.send_json({"type": "set_settings", "settings": {"bot_level": "easy"}})
    until(host, "room")
    players = room.room_json()["room"]["players"]
    bot_levels = [p["bot_level"] for p in players if p["is_bot"]]
    check("уровень бота задаётся отдельно, общей настройки сложности нет",
          bot_levels == ["hard"] and "bot_level" not in room.settings, (bot_levels, room.settings.get("bot_level")))
    host.send_json({"type": "set_bot_level", "sid": bot_sid, "level": "идиот"})
    check("неизвестная сложность бота отвергнута", "сложность" in error_of(host).lower())
    host.send_json({"type": "set_bot_level", "sid": host_sid, "level": "easy"})
    check("сложность нельзя задать месту человека", "человек" in error_of(host).lower())
    host.send_json({"type": "remove_seat", "sid": bot_sid})
    until(host, "room")
    check("список сложностей не пуст", len(BOT_LEVELS) == 3, BOT_LEVELS)

    # FIND-014: seed от клиента не принимается
    params = inspect.signature(rooms_mod.Room.start_game).parameters
    check("FIND-014: start_game не принимает seed", "seed" not in params, list(params))

    # FIND-006: лимит мест, подмена имени
    for _ in range(7):
        host.send_json({"type": "add_bot"})
        until(host, "room")
    check("FIND-006: за столом ровно MAX_SEATS мест", len(room.seats) == security.MAX_SEATS, len(room.seats))
    host.send_json({"type": "add_bot"})
    check("FIND-006: 9-й бот отвергнут", "максимум" in error_of(host))

    # убираем ботов, чтобы дальше играть двумя людьми
    for seat in list(room.seats)[1:]:
        host.send_json({"type": "remove_seat", "sid": seat.sid})
        until(host, "room")

    # FIND-013: подмена имени — второму игроку занятое имя не отдаём
    with connect("http://127.0.0.1:8000") as guest:
        guest.send_json({"type": "join_room", "room": room_id, "name": room.seats[0].name})
        until(guest, "welcome")
        names = [s.name for s in room.seats]
        check("FIND-013: занятое имя не выдано", len(set(names)) == len(names), names)

        # FIND-003: лимит попыток входа
        codes = {"notfound": 0, "limited": 0}
        for i in range(80):
            guest.send_json({"type": "join_room", "room": "deadbeef%04d" % i, "name": "X"})
            msg = error_of(guest)
            codes["limited" if "Слишком много" in msg else "notfound"] += 1
        check("FIND-003: перебор кодов упирается в лимит",
              codes["limited"] > 0 and codes["notfound"] > 0, codes)

        # FIND-004: чужое место -> бот, жертве уведомление и запрет ходов
        guest_sid = next(s.sid for s in room.seats if s.sid != host_sid)
        host.send_json({"type": "start_game"})
        until(host, "state")
        until(guest, "state")
        host.send_json({"type": "toggle_bot", "sid": guest_sid, "is_bot": True})
        note = until(guest, "notice")
        check("FIND-004: жертва уведомлена о передаче места боту", "бот" in note["message"].lower(), note["message"])
        guest.send_json({"type": "action", "action": {"type": "take"}})
        check("FIND-004: ходы места-бота отвергнуты", "бот" in error_of(guest))

        # FIND-009: лимит частоты чата
        for i in range(12):
            host.send_json({"type": "chat", "text": f"сообщение {i}"})
        message = error_of(host)
        check("FIND-009: флуд в чат ограничен", "Слишком часто" in message, message)

# ---------------------------------------------------- прочие ограничения ---
check("FIND-009: история чата ограничена", security.MAX_CHAT_HISTORY <= 500, security.MAX_CHAT_HISTORY)
check("FIND-007: лимиты длин заданы",
      security.MAX_NAME <= 64 and security.MAX_ROOM_NAME <= 120 and security.MAX_CHAT_LEN <= 1000)

import server.app as app_mod  # noqa: E402  (нужен для подмены лимитера в тестах)


def with_fresh_limiter(fn):
    """Лимиты частоты за прошлые тесты не должны мешать проверке текущей."""
    saved = app_mod.limiter
    app_mod.limiter = security.RateLimiter()
    try:
        return fn()
    finally:
        app_mod.limiter = saved


# FIND-008: лимит числа столов
def _check_max_rooms() -> str:
    with connect() as ws:
        base = len(manager.rooms)
        ws.send_json({"type": "create_room", "name": "лимит 1"})
        until(ws, "welcome")
        ws.send_json({"type": "create_room", "name": "лимит 2"})
        until(ws, "welcome")
        ws.send_json({"type": "create_room", "name": "лишний"})
        return error_of(ws)


saved_max = rooms_mod.MAX_ROOMS
base_rooms = len(manager.rooms)
rooms_mod.MAX_ROOMS = base_rooms + 2
try:
    message = with_fresh_limiter(_check_max_rooms)
finally:
    rooms_mod.MAX_ROOMS = saved_max
check("FIND-008: лимит числа столов", "на сервере слишком много" in message.lower(), message)


# FIND-008: лимит частоты создания столов
def _check_create_rate() -> str:
    with connect() as ws:
        for _ in range(12):
            ws.send_json({"type": "create_room", "name": "спам"})
        for _ in range(60):
            msg = ws.receive_json()
            if msg.get("type") == "error" and "новых столов" in msg.get("message", ""):
                return msg["message"]
        return ""


message = with_fresh_limiter(_check_create_rate)
check("FIND-008: лимит частоты создания столов", "новых столов" in message, message)

# ------------------------------------------- устойчивость и протокол ---
with connect() as ws:
    ws.send_text("это не json")
    check("мусор вместо JSON — понятная ошибка", "Некоррект" in error_of(ws))
    ws.send_json(["не", "объект"])
    check("сообщение-массив отвергнуто", "объект" in error_of(ws) or "Некоррект" in error_of(ws))
    ws.send_json({"type": "create_room", "name": "проверка ошибок"})
    until(ws, "welcome")
    ws.send_json({"type": "нет такого"})
    check("неизвестный тип отвергнут", "Неизвестный" in error_of(ws))
    ws.send_json({"type": "ping"})
    check("соединение живо после мусора", until(ws, "pong")["type"] == "pong")
    ws.send_json({"type": "action", "action": "строка"})
    message = error_of(ws)
    check("действие не-объект отвергнуто", "Некорректное действие" in message or "не идёт" in message, message)

# FIND-011: нет утечки текста исключений
source = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server", "app.py"),
              encoding="utf-8").read()
check("FIND-011: текст исключений не уходит клиенту", "Ошибка сервера: {exc}" not in source)

# FIND-010: заголовки безопасности
resp = client.get("/")
missing = [h for h in ("Content-Security-Policy", "X-Content-Type-Options", "X-Frame-Options",
                       "Referrer-Policy", "Permissions-Policy") if h not in resp.headers]
check("FIND-010: заголовки безопасности на месте", not missing, missing or resp.headers.get("Content-Security-Policy", "")[:40])

# QR и адреса для подключения: без text — отказ, текст обрезается, адреса только приватные
resp = client.get("/api/qr.svg")
check("QR: без параметра text — 400", resp.status_code == 400, str(resp.status_code))
resp = client.get("/api/qr.svg", params={"text": "http://192.168.1.5:8777/#room=abc"})
check("QR: ссылка на стол рендерится в SVG",
      resp.status_code == 200 and resp.headers.get("content-type", "").startswith("image/svg+xml"),
      resp.headers.get("content-type", ""))
net = client.get("/api/net").json()
check("сеть: отдаёт только приватные адреса",
      all(not a.startswith(("127.", "0.", "8.8.")) for a in net.get("addresses", [])) and "port" in net,
      str(net))

# манифест веб-приложения: без него ярлык с главного экрана открывается
# с адресной строкой и вкладками
resp = client.get("/manifest.webmanifest")
manifest_ok = (resp.status_code == 200
               and resp.headers.get("content-type", "").startswith("application/manifest+json"))
try:
    import json as _json
    data = _json.loads(resp.text)
    manifest_ok = manifest_ok and data.get("display") == "fullscreen" and bool(data.get("icons"))
except Exception:
    manifest_ok = False
check("манифест: открывается во весь экран и содержит значки", manifest_ok,
      resp.headers.get("content-type", ""))

run_sh = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "run.sh"), encoding="utf-8").read()
check("FIND-010: по умолчанию слушаем только localhost",
      'HOST:-127.0.0.1' in run_sh and "--ws-max-size" in run_sh and "--no-server-header" in run_sh)

print()
if FAILED:
    print(f"ПРОВАЛ: {len(FAILED)} проверок — " + "; ".join(FAILED))
    sys.exit(1)
print("все проверки защиты пройдены")
