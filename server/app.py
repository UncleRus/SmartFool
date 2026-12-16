"""Веб-сервер «Умного дурака»: Starlette + WebSocket.

Точка входа: ``uvicorn server.app:app``.  Отдаёт статику из ``static`` (там же
SVG-карты) и держит одно WebSocket-соединение ``/ws`` на игрока.

Протокол (JSON):
  клиент -> сервер
    {"type":"create_room","name":..,"room_name":..,"settings":{..}}
    {"type":"join_room","room":..,"name":..,"token":..}
    {"type":"set_settings","settings":{..}}        (хост, лобби)
    {"type":"add_bot"}                              (хост, лобби)
    {"type":"remove_seat","sid":..}                 (хост, лобби)
    {"type":"toggle_bot","sid":..,"is_bot":bool}    (хост)
    {"type":"set_bot_level","sid":..,"level":"easy"|"normal"|"hard"} (хост)
    {"type":"start_game"}
    {"type":"back_to_lobby"}                        (хост, после партии)
    {"type":"action","action":{..}}                 (в игре)
    {"type":"chat","text":..}
  сервер -> клиент
    {"type":"welcome","sid":..,"token":..}
    {"type":"room",..}                              (состояние лобби)
    {"type":"state",..}                             (личное представление игры)
    {"type":"game_over",..}
    {"type":"chat","name":..,"text":..}
    {"type":"notice","message":..}                  (системное уведомление)
    {"type":"error","message":..}

Все данные из сети проходят проверку (server/security.py): длины, диапазоны
настроек, лимиты частоты, белый список Origin для WebSocket.  Число мест за
столом, число столов и задержка ботов ограничены на сервере.
"""
from __future__ import annotations

import io
import json
import logging
import os

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Mount, Route, WebSocketRoute
from starlette.staticfiles import StaticFiles
from starlette.websockets import WebSocket, WebSocketDisconnect

from .engine import GameError
from .netinfo import local_addresses
from .rooms import RoomManager, clean_level
from .version import APP_VERSION
from .security import (
    LIMIT_ACTION,
    LIMIT_CHAT,
    LIMIT_CREATE,
    LIMIT_JOIN,
    MAX_CHAT_LEN,
    MAX_NAME,
    RateLimiter,
    clean_text,
    origin_allowed,
    origin_hint,
)

log = logging.getLogger("durak")

# В обычном запуске файлы лежат рядом с пакетом server/; в мобильном
# приложении их распаковывают в каталог данных, и путь задаётся переменной.
BASE_DIR = os.path.abspath(
    os.environ.get("DURAK_BASE_DIR") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)
STATIC_DIR = os.path.join(BASE_DIR, "static")

manager = RoomManager()
limiter = RateLimiter()

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
        "connect-src 'self' ws: wss:; object-src 'none'; base-uri 'none'; "
        "form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "geolocation=(), microphone=(), camera=()",
}


class SecurityMiddleware(BaseHTTPMiddleware):
    """Свежая статика после правок + заголовки безопасности."""

    async def dispatch(self, request, call_next):
        resp = await call_next(request)
        path = request.url.path
        if path == "/" or path.startswith("/static/"):
            resp.headers["Cache-Control"] = "no-cache, must-revalidate"
        for name, value in SECURITY_HEADERS.items():
            resp.headers.setdefault(name, value)
        return resp


async def index(request: Request) -> FileResponse:
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))


async def manifest(request: Request) -> FileResponse:
    """Манифест веб-приложения: по нему ярлык на главном экране открывается
    во весь экран, без адресной строки и вкладок."""
    return FileResponse(
        os.path.join(STATIC_DIR, "manifest.webmanifest"),
        media_type="application/manifest+json",
    )


async def health(request: Request) -> JSONResponse:
    return JSONResponse({"ok": True, "version": APP_VERSION, "rooms": len(manager.rooms)})


async def net_info(request: Request) -> JSONResponse:
    """Адреса, по которым игру видят другие устройства в той же сети."""
    port = request.url.port or 80
    return JSONResponse({"addresses": local_addresses(), "port": port})


async def qr_svg(request: Request) -> Response:
    """QR-код ссылки на стол: клиенту не надо диктовать адрес и код."""
    text = clean_text(request.query_params.get("text"), 300)
    if not text:
        return JSONResponse({"error": "Нужен параметр text"}, status_code=400)
    import segno

    buf = io.BytesIO()
    try:
        segno.make(text, error="m").save(buf, kind="svg", scale=5, border=2,
                                        dark="#0d2a1e", light="#ffffff")
    except (ValueError, TypeError):
        return JSONResponse({"error": "Слишком длинный текст для QR-кода"}, status_code=400)
    return Response(buf.getvalue(), media_type="image/svg+xml",
                    headers={"Cache-Control": "no-store"})


class Session:
    """Состояние одного WebSocket-подключения."""

    def __init__(self, ws: WebSocket) -> None:
        self.ws = ws
        self.room = None
        self.seat = None


async def _send(ws: WebSocket, msg: dict) -> None:
    await ws.send_json(msg)


async def ws_endpoint(ws: WebSocket) -> None:
    # Защита от cross-site WebSocket hijacking: браузер всегда присылает
    # Origin, и подделать его со страницы нельзя. Чужой сайт — отклоняем.
    origin = ws.headers.get("origin")
    if not origin_allowed(origin, ws.headers.get("host")):
        log.warning("WebSocket отклонён: Origin=%r Host=%r. %s",
                    origin, ws.headers.get("host"), origin_hint())
        await ws.close(code=1008)
        return
    await ws.accept()
    session = Session(ws)
    peer = ws.client.host if ws.client else "unknown"

    async def seat_send(msg: dict) -> None:
        await _send(ws, msg)

    try:
        while True:
            try:
                msg = await ws.receive_json()
            except json.JSONDecodeError:
                await _send(ws, {"type": "error", "message": "Некорректное сообщение"})
                continue
            if not isinstance(msg, dict):
                await _send(ws, {"type": "error", "message": "Ожидается объект JSON"})
                continue
            try:
                await _dispatch(session, msg, seat_send, peer)
            except GameError as exc:
                await _send(ws, {"type": "error", "message": str(exc)})
            except Exception:  # noqa: BLE001 - не роняем соединение
                log.exception("Необработанная ошибка при обработке %r", msg.get("type"))
                await _send(ws, {"type": "error", "message": "Внутренняя ошибка сервера"})
    except WebSocketDisconnect:
        pass
    finally:
        await _on_disconnect(session)


async def _dispatch(session: Session, msg: dict, seat_send, peer: str) -> None:
    t = msg.get("type")

    if t == "create_room":
        if not limiter.allow(f"create:{peer}", LIMIT_CREATE):
            raise GameError("Слишком много новых столов — подождите минуту")
        room = manager.create(msg.get("room_name") or "")
        room.apply_settings(msg.get("settings") or {})
        seat = room.add_seat(clean_text(msg.get("name"), MAX_NAME, default="Хост"))
        room.host_sid = seat.sid
        seat.send = seat_send
        session.room, session.seat = room, seat
        await _send(session.ws, {"type": "welcome", "sid": seat.sid, "token": seat.token, "room": room.id})
        await room.send_state()
        return

    if t == "join_room":
        if not limiter.allow(f"join:{peer}", LIMIT_JOIN):
            raise GameError("Слишком много попыток входа — подождите")
        room = manager.get(str(msg.get("room") or ""))
        if room is None:
            raise GameError("Комната не найдена")
        seat = await room.join_seat(msg.get("name") or "", msg.get("token"))
        seat.send = seat_send
        seat.connected = True
        session.room, session.seat = room, seat
        # человек вернулся за своё место — движок и журнал должны это знать
        room._sync_game_seat(seat)
        await _send(session.ws, {"type": "welcome", "sid": seat.sid, "token": seat.token, "room": room.id})
        await room.send_state()
        # после возвращения человека могло стать снова его (или уже бота) — пересмотрим
        room.kick_bots()
        return

    if t == "ping":
        await _send(session.ws, {"type": "pong"})
        return

    room = session.room
    seat = session.seat
    if room is None or seat is None:
        raise GameError("Сначала войдите в комнату")

    def require_host() -> None:
        if room.host_sid != seat.sid:
            raise GameError("Это действие доступно только ведущему")

    if t == "set_settings":
        require_host()
        room.apply_settings(msg.get("settings") or {})
        await room.send_state()

    elif t == "add_bot":
        require_host()
        if room.state != "lobby":
            raise GameError("Добавлять ботов можно только в лобби")
        name = clean_text(msg.get("name"), MAX_NAME) or room.next_bot_name()
        level = msg.get("bot_level")
        if level is not None:
            level = clean_level(level)
        room.add_seat(name, is_bot=True, bot_level=level)
        await room.send_state()

    elif t == "remove_seat":
        require_host()
        if room.state != "lobby":
            raise GameError("Убирать места можно только в лобби")
        sid = msg.get("sid")
        seat2 = room.find_by_sid(sid) if sid else None
        if seat2 is None:
            raise GameError("Место не найдено")
        if seat2.sid == session.seat.sid:
            raise GameError("Нельзя убрать себя")
        await room.remove_seat(sid)
        manager.drop_if_empty(room)

    elif t == "toggle_bot":
        require_host()
        target = msg.get("sid") or seat.sid
        level = msg.get("bot_level")
        if level is not None:
            level = clean_level(level)
        seat2 = await room.set_bot(target, bool(msg.get("is_bot")), level)
        if seat2.sid != seat.sid and seat2.send is not None:
            note = ("Ведущий передал ваше место боту" if seat2.is_bot
                    else "Ведущий вернул вам управление местом")
            try:
                await seat2.send({"type": "notice", "message": note})
            except Exception:  # noqa: BLE001
                seat2.connected = False
                room._sync_game_seat(seat2)
        await room.send_state()
        if room.state == "playing":
            await room.sync_first()
            await room.sync_break()
            room.kick_bots()

    elif t == "set_bot_level":
        require_host()
        sid2 = msg.get("sid")
        if not sid2:
            raise GameError("Не указано место")
        await room.set_bot_level(sid2, msg.get("level"))
        await room.send_state()

    elif t == "start_game":
        require_host()
        # seed не принимаем от клиента: иначе ведущий знал бы расклад
        await room.start_game()

    elif t == "back_to_lobby":
        require_host()
        if room.state != "playing" or (room.game and not room.game.finished):
            raise GameError("Вернуться в лобби можно после окончания партии")
        await room.back_to_lobby()

    elif t == "action":
        if not limiter.allow(f"act:{seat.sid}", LIMIT_ACTION):
            raise GameError("Слишком много действий подряд — подождите")
        action = msg.get("action")
        if not isinstance(action, dict):
            raise GameError("Некорректное действие")
        await room.handle_action(seat.sid, action)

    elif t == "chat":
        if not limiter.allow(f"chat:{seat.sid}", LIMIT_CHAT):
            raise GameError("Слишком часто пишете — подождите пару секунд")
        text = clean_text(msg.get("text"), MAX_CHAT_LEN)
        if text:
            await room.add_chat(seat, text)

    elif t == "ping":
        await _send(session.ws, {"type": "pong"})

    else:
        raise GameError(f"Неизвестный тип сообщения: {t}")


async def _on_disconnect(session: Session) -> None:
    room, seat = session.room, session.seat
    if room is None or seat is None:
        return
    seat.connected = False
    seat.send = None
    if room.state == "lobby":
        # в лобби просто убираем место
        await room.remove_seat(seat.sid)
        manager.drop_if_empty(room)
    else:
        # в игре место остаётся, им управляет бот (подмена человека)
        if room.game is not None and not room.game.finished:
            room._sync_game_seat(seat)
            await room.send_state()
            await room.sync_first()
            await room.sync_break()
            room.kick_bots()


app = Starlette(
    routes=[
        Route("/", index),
        Route("/manifest.webmanifest", manifest),
        Route("/api/health", health),
        Route("/api/net", net_info),
        Route("/api/qr.svg", qr_svg),
        WebSocketRoute("/ws", ws_endpoint),
        Mount("/static", app=StaticFiles(directory=STATIC_DIR), name="static"),
    ],
    middleware=[Middleware(SecurityMiddleware)],
)
