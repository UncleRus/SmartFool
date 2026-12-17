"""Комнаты, места игроков и подмена игрока компьютером.

Модуль не знает про HTTP: он оперирует местами (Seat), комнатой (Room) и
рассылкой сообщений через переданную функцию ``send``.  Такое разделение
позволяет тестировать логику лобби и ботов без сети (см. tools/ws_test.py).
"""
from __future__ import annotations

import asyncio
import random
import secrets

from .ai import DEFAULT_BOT_LEVEL, LEVEL_LABELS, bot_choose
from .engine import DurakGame, GameError, PHASE_BREAK, PHASE_LINGER, PHASE_FIRST, PHASE_FIRST
from .security import (
    MAX_BOT_DELAY,
    MAX_CHAT_HISTORY,
    MAX_NAME,
    MAX_ROOM_NAME,
    MAX_ROOMS,
    MAX_SEATS,
    MIN_BOT_DELAY,
    BOT_LEVELS,
    ROOM_ID_BYTES,
    clean_settings,
    clean_text,
)


def clean_level(value) -> str:
    level = str(value if value is not None else "").strip().lower()
    if level not in BOT_LEVELS:
        raise GameError("Сложность бота бывает «простак», «обычный» или «хитрец»")
    return level

DEFAULT_SETTINGS = {
    "deck_size": 36,
    "num_decks": 1,
    "num_rounds": 6,
    "multiplier": 5,
    "price": 10.0,
    "bot_delay": 1.5,
    "throw_mode": "priority",
}


class Seat:
    def __init__(self, name: str, is_bot: bool = False, bot_level: str | None = None) -> None:
        self.sid = secrets.token_hex(4)
        self.token = secrets.token_hex(16)
        self.name = clean_text(name, MAX_NAME, default="Бот" if is_bot else "Игрок")
        self.is_bot = is_bot
        # сложность конкретного бота: у каждого своя, общей настройки нет
        if is_bot and bot_level is None:
            bot_level = DEFAULT_BOT_LEVEL
        self.bot_level = bot_level
        self.connected = True
        self.send = None  # async callable(dict) -> None

    def public(self, idx: int, host_sid: str) -> dict:
        level = self.bot_level or DEFAULT_BOT_LEVEL
        return {
            "seat": idx,
            "sid": self.sid,
            "name": self.name,
            "is_bot": self.is_bot,
            "bot_level": level if self.is_bot else None,
            "bot_level_label": LEVEL_LABELS.get(level, "") if self.is_bot else "",
            "connected": self.connected,
            "is_host": self.sid == host_sid,
        }


class Room:
    def __init__(self, room_id: str, name: str) -> None:
        self.id = room_id
        self.name = name
        self.seats: list[Seat] = []
        self.host_sid: str | None = None
        self.settings = dict(DEFAULT_SETTINGS)
        self.game: DurakGame | None = None
        self.state = "lobby"  # lobby | playing
        self.chat: list[dict] = []
        self._lock = asyncio.Lock()
        self._bot_task: asyncio.Task | None = None
        self._break_task: asyncio.Task | None = None
        self._first_task: asyncio.Task | None = None
        self._linger_task: asyncio.Task | None = None
        self._turn_seq = 0

    # ------------------------------------------------------------------ #
    # сериализация
    # ------------------------------------------------------------------ #
    def room_json(self) -> dict:
        return {
            "type": "room",
            "room": {
                "id": self.id,
                "name": self.name,
                "state": self.state,
                "host_sid": self.host_sid,
                "settings": {k: v for k, v in self.settings.items() if k != "bot_delay"},
                "players": [s.public(i, self.host_sid) for i, s in enumerate(self.seats)],
            },
        }

    async def broadcast(self, msg: dict, only: Seat | None = None) -> None:
        targets = [only] if only is not None else self.seats
        for seat in targets:
            if seat.send is not None and seat.connected:
                try:
                    await seat.send(msg)
                except Exception:  # noqa: BLE001 - разрыв соединения не должен рушить комнату
                    seat.connected = False

    async def send_state(self) -> None:
        """Разослать каждому подключённому игроку его собственное представление."""
        if self.game is None:
            await self.broadcast(self.room_json())
            return
        # в игре представление у каждого своё, но общие сведения о столе нужны всем
        # (иначе клиент, подключившийся к идущей партии, не знает ни имени стола, ни кода)
        await self.broadcast(self.room_json())
        for i, seat in enumerate(self.seats):
            if seat.send is not None and seat.connected:
                try:
                    await seat.send(self._decorate_view(self.game.view(i)))
                except Exception:  # noqa: BLE001
                    seat.connected = False
        if self.game.finished:
            await self.broadcast(
                {
                    "type": "game_over",
                    "results": self.game.round_results,
                    "balances": self.game.balances,
                    "money": self.game.money,
                    "scores": self.game.scores,
                }
            )

    # ------------------------------------------------------------------ #
    # места
    # ------------------------------------------------------------------ #
    def find_by_token(self, token: str | None) -> Seat | None:
        if not token:
            return None
        for s in self.seats:
            if s.token == token:
                return s
        return None

    def find_by_sid(self, sid: str) -> Seat | None:
        for s in self.seats:
            if s.sid == sid:
                return s
        return None

    def add_seat(self, name: str, is_bot: bool = False, bot_level: str | None = None) -> Seat:
        if len(self.seats) >= MAX_SEATS:
            raise GameError(f"За столом уже максимум мест ({MAX_SEATS})")
        seat = Seat(name, is_bot, bot_level)
        low = seat.name.lower()
        if any(s.name.lower() == low for s in self.seats):
            raise GameError(f"Имя «{seat.name}» уже занято за этим столом")
        self.seats.append(seat)
        if self.host_sid is None:
            self.host_sid = seat.sid
        return seat

    def next_bot_name(self) -> str:
        """Свободное имя для нового бота (имена за столом уникальны)."""
        used = {s.name for s in self.seats}
        n = 1
        while f"Бот {n}" in used:
            n += 1
        return f"Бот {n}"

    async def join_seat(self, name: str, token: str | None) -> Seat:
        """Занять (или вернуть по токену) место за столом — под блокировкой."""
        async with self._lock:
            seat = self.find_by_token(token)
            if seat is not None:
                seat.connected = True
                return seat
            if self.state == "playing":
                raise GameError("Игра уже идёт — присоединиться нельзя")
            if len(self.seats) >= MAX_SEATS:
                raise GameError("За столом уже максимум игроков")
            name = clean_text(name, MAX_NAME)
            if not name or any(s.name.lower() == name.lower() for s in self.seats):
                # чужое имя не занимаем: под ним вас не отличить от другого игрока
                name = self._free_player_name()
            return self.add_seat(name)

    def _free_player_name(self) -> str:
        used = {s.name for s in self.seats}
        n = 1
        while f"Игрок {n}" in used:
            n += 1
        return f"Игрок {n}"

    async def set_bot(self, sid: str, is_bot: bool, bot_level: str | None = None) -> Seat:
        """Перевести место в бота (или вернуть управление) — под блокировкой."""
        async with self._lock:
            seat = self.find_by_sid(sid)
            if seat is None:
                raise GameError("Место не найдено")
            seat.is_bot = bool(is_bot)
            if seat.is_bot:
                if bot_level is not None:
                    seat.bot_level = clean_level(bot_level)
                if seat.bot_level is None:
                    seat.bot_level = DEFAULT_BOT_LEVEL
            else:
                seat.bot_level = None
            self._sync_game_seat(seat)
            return seat

    async def set_bot_level(self, sid: str, level: str) -> Seat:
        """Сменить сложность конкретного бота — под блокировкой."""
        async with self._lock:
            seat = self.find_by_sid(sid)
            if seat is None:
                raise GameError("Место не найдено")
            if not seat.is_bot:
                raise GameError("Это место занимает человек — сложность задаётся только боту")
            seat.bot_level = clean_level(level)
            self._sync_game_seat(seat)
            return seat

    async def add_chat(self, seat: Seat, text: str) -> None:
        entry = {"type": "chat", "name": seat.name, "text": text}
        self.chat.append(entry)
        if len(self.chat) > MAX_CHAT_HISTORY:
            del self.chat[: len(self.chat) - MAX_CHAT_HISTORY]
        await self.broadcast(entry)

    async def remove_seat(self, sid: str) -> None:
        async with self._lock:
            self.seats = [s for s in self.seats if s.sid != sid]
            if self.host_sid == sid:
                humans = [s for s in self.seats if not s.is_bot]
                self.host_sid = (humans[0] if humans else (self.seats[0] if self.seats else None)).sid if self.seats else None
            if not self.seats:
                return
            await self.send_state()

    # ------------------------------------------------------------------ #
    # лобби -> игра
    # ------------------------------------------------------------------ #
    def apply_settings(self, settings: dict) -> None:
        self.settings = clean_settings(settings, self.settings)

    def can_start(self) -> tuple[bool, str]:
        if self.state != "lobby":
            return False, "Игра уже идёт"
        if len(self.seats) < 2:
            return False, "Нужно минимум 2 места"
        try:
            DurakGame(
                self._players_for_game(),
                deck_size=int(self.settings["deck_size"]),
                num_decks=int(self.settings["num_decks"]),
                num_rounds=int(self.settings["num_rounds"]),
                multiplier=int(self.settings["multiplier"]),
                price=float(self.settings["price"]),
                throw_mode=self.settings.get("throw_mode", "priority"),
            )
        except GameError as exc:
            return False, str(exc)
        return True, ""

    def _effective_bot_level(self, seat: Seat) -> str:
        return seat.bot_level or DEFAULT_BOT_LEVEL

    def _players_for_game(self) -> list[dict]:
        return [
            {"id": s.sid, "name": s.name, "is_bot": s.is_bot,
             # отключившийся человек: за место играет компьютер, но место остаётся его
             "stand_in": (not s.is_bot) and not s.connected,
             "bot_level": self._effective_bot_level(s) if (s.is_bot or not s.connected) else None}
            for s in self.seats
        ]

    def _decorate_view(self, view: dict) -> dict:
        """Добавить к представлению игры подписи сложности ботов."""
        for pl in view.get("players", []):
            lvl = pl.get("bot_level") if (pl.get("is_bot") or pl.get("stand_in")) else None
            pl["bot_level_label"] = LEVEL_LABELS.get(lvl, "") if lvl else ""
        return view

    def _sync_game_seat(self, seat: Seat | None) -> None:
        """После смены бота/сложности/связи в лобби или в партии — обновить движок."""
        if self.game is None or seat is None:
            return
        idx = next((i for i, s in enumerate(self.seats) if s.sid == seat.sid), None)
        if idx is None or idx >= len(self.game.players):
            return
        # место человека без связи ведёт компьютер, пока игрок не вернётся
        stand_in = (not seat.is_bot) and not seat.connected
        self.game.set_seat_state(
            idx, seat.is_bot, self._effective_bot_level(seat),
            stand_in=stand_in,
        )

    def _sync_all_game_seats(self) -> None:
        for seat in self.seats:
            self._sync_game_seat(seat)

    async def start_game(self) -> None:
        ok, reason = self.can_start()
        if not ok:
            raise GameError(reason)
        self.game = DurakGame(
            self._players_for_game(),
            deck_size=int(self.settings["deck_size"]),
            num_decks=int(self.settings["num_decks"]),
            num_rounds=int(self.settings["num_rounds"]),
            multiplier=int(self.settings["multiplier"]),
            price=float(self.settings["price"]),
            throw_mode=self.settings.get("throw_mode", "priority"),
            # сдачу определяет сервер: клиент, задающий seed, знал бы расклад
            seed=secrets.randbits(64),
        )
        self.state = "playing"
        await self.send_state()
        await self.sync_first()
        self.kick_bots()

    async def back_to_lobby(self) -> None:
        self.game = None
        self.state = "lobby"
        await self.broadcast(self.room_json())

    # ------------------------------------------------------------------ #
    # боты
    # ------------------------------------------------------------------ #
    def _is_bot_seat(self, idx: int) -> bool:
        if idx >= len(self.seats):
            # место уже покинуто — считаем ботом, чтобы не ждать его подтверждения
            return True
        seat = self.seats[idx]
        return seat.is_bot or not seat.connected

    # ------------------------------------------------------------------ #
    # пауза между конами
    # ------------------------------------------------------------------ #
    async def sync_break(self) -> None:
        """Боты подтверждают следующий кон сразу; ждём только людей и таймер."""
        g = self.game
        if g is None or g.finished or g.phase != PHASE_BREAK:
            return
        bots = [i for i in range(g.n) if i not in g.ready and self._is_bot_seat(i)]
        if bots:
            for i in bots:
                g.mark_ready(i)
            await self.send_state()
            if g.finished:
                return
            if g.phase != PHASE_BREAK:
                self.kick_bots()
                return
        if self._break_task is None or self._break_task.done():
            self._break_task = asyncio.create_task(self._break_timer())

    # ------------------------------------------------------------------ #
    # первый ход первого кона: ждём, что игроки увидели младший козырь
    # ------------------------------------------------------------------ #
    async def sync_first(self) -> None:
        """Показ младшего козыря идёт сам по времени: подтверждений не ждём."""
        g = self.game
        if g is None or g.finished or g.phase != PHASE_FIRST:
            return
        if self._first_task is None or self._first_task.done():
            self._first_task = asyncio.create_task(self._first_timer())

    async def sync_linger(self) -> None:
        """Последние карты кона повисят несколько секунд, потом покажем итоги."""
        g = self.game
        if g is None or g.finished or g.phase != PHASE_LINGER:
            return
        if self._linger_task is None or self._linger_task.done():
            self._linger_task = asyncio.create_task(self._linger_timer())

    async def _linger_timer(self) -> None:
        try:
            while True:
                g = self.game
                if g is None or g.finished or g.phase != PHASE_LINGER:
                    return
                left = g.linger_left()
                if left <= 0:
                    break
                await asyncio.sleep(left + 0.02)
            async with self._lock:
                g = self.game
                if g is None or g.finished or g.phase != PHASE_LINGER:
                    return
                g.finish_linger()
                self._turn_seq += 1
                await self.send_state()
            if self.game is not None and not self.game.finished and self.game.phase == PHASE_BREAK:
                await self.sync_break()
            await self.sync_first()
            self.kick_bots()
        except asyncio.CancelledError:
            raise

    async def _first_timer(self) -> None:
        """Через несколько секунд после показа карты ход начинается сам."""
        try:
            while True:
                g = self.game
                if g is None or g.finished or g.phase != PHASE_FIRST:
                    return
                left = g.first_left()
                if left <= 0:
                    break
                await asyncio.sleep(left + 0.02)
            async with self._lock:
                g = self.game
                if g is None or g.finished or g.phase != PHASE_FIRST:
                    return
                g.start_first_turn()
                self._turn_seq += 1
                await self.send_state()
            self.kick_bots()
        except asyncio.CancelledError:
            raise

    async def _break_timer(self) -> None:
        """Через отведённую паузу кон начинается сам — даже если кто-то не подтвердил."""
        try:
            while True:
                g = self.game
                if g is None or g.finished or g.phase != PHASE_BREAK:
                    return
                left = g.break_left()
                if left <= 0:
                    break
                await asyncio.sleep(left + 0.02)
            async with self._lock:
                g = self.game
                if g is None or g.finished or g.phase != PHASE_BREAK:
                    return
                g.start_pending_round()
                self._turn_seq += 1
                await self.send_state()
            # новый кон после ничьей начинается с показа младшего козыря
            await self.sync_first()
            self.kick_bots()
        except asyncio.CancelledError:
            raise

    def kick_bots(self) -> None:
        """Запустить драйвер ботов, если сейчас ход компьютерного места."""
        if self.game is None or self.game.finished:
            return
        cur = self.game.current
        if cur is None or not self._is_bot_seat(cur):
            return
        if self._bot_task is None or self._bot_task.done():
            self._bot_task = asyncio.create_task(self._bot_driver())

    async def _bot_driver(self) -> None:
        try:
            while self.game is not None and not self.game.finished:
                cur = self.game.current
                if cur is None or not self._is_bot_seat(cur):
                    break
                delay = float(self.settings.get("bot_delay", 1.5))
                delay = min(max(delay, MIN_BOT_DELAY), MAX_BOT_DELAY)
                # лёгкий разброс: боты не должны отбивать как метроном, человеку
                # нужно время разглядеть, что произошло на столе
                await asyncio.sleep(delay * (0.9 + random.random() * 0.25))
                async with self._lock:
                    if self.game is None or self.game.finished or self.game.current != cur:
                        continue
                    self._turn_seq += 1
                    try:
                        level = None
                        if 0 <= cur < len(self.seats):
                            level = self.seats[cur].bot_level
                        level = level or DEFAULT_BOT_LEVEL
                        action = bot_choose(self.game, cur, level)
                    except Exception:  # noqa: BLE001
                        action = self._safe_action(cur)
                    try:
                        self.game.apply(cur, action)
                    except GameError:
                        self.game.apply(cur, self._safe_action(cur))
                    await self.send_state()
                if self.game.finished:
                    break
                await self.sync_linger()
                if self.game.phase == PHASE_LINGER:
                    break
                await self.sync_first()
                if self.game.phase == PHASE_FIRST:
                    break
                await self.sync_break()
        except asyncio.CancelledError:
            raise

    def _safe_action(self, p: int) -> dict:
        """Ход «всё равно что-то сделать», если бот вернул недопустимое."""
        g = self.game
        assert g is not None
        phase = g.phase
        if phase == "attack":
            first = g.hands[p][0]
            return {"type": "attack", "cards": [first["id"]]}
        if phase == "defend":
            return {"type": "take"}
        if phase == "throw":
            return {"type": "pass"}
        raise GameError("Нет хода по умолчанию")

    # ------------------------------------------------------------------ #
    # действия игрока
    # ------------------------------------------------------------------ #
    async def handle_action(self, sid: str, action: dict) -> None:
        if self.game is None or self.state != "playing":
            raise GameError("Игра не идёт")
        idx = next((i for i, s in enumerate(self.seats) if s.sid == sid), None)
        if idx is None:
            raise GameError("Вы не за этим столом")
        if self.seats[idx].is_bot:
            raise GameError("Это место под управлением бота — за него ходит компьютер")
        async with self._lock:
            if self.game.finished:
                raise GameError("Партия завершена")
            try:
                self.game.apply(idx, action)
            except GameError:
                raise
            self._turn_seq += 1
            await self.send_state()
        if self.game.finished:
            return
        await self.sync_linger()
        await self.sync_first()
        if self.game.phase in (PHASE_FIRST, PHASE_LINGER):
            return
        await self.sync_break()
        self.kick_bots()


class RoomManager:
    def __init__(self) -> None:
        self.rooms: dict[str, Room] = {}

    def create(self, name: str) -> Room:
        if len(self.rooms) >= MAX_ROOMS:
            raise GameError("На сервере слишком много столов — попробуйте позже")
        room_id = secrets.token_hex(ROOM_ID_BYTES)
        while room_id in self.rooms:
            room_id = secrets.token_hex(ROOM_ID_BYTES)
        room = Room(room_id, clean_text(name, MAX_ROOM_NAME, default=f"Стол {room_id}"))
        self.rooms[room_id] = room
        return room

    def get(self, room_id: str) -> Room | None:
        return self.rooms.get(room_id)

    def drop_if_empty(self, room: Room) -> None:
        if not room.seats and room.id in self.rooms:
            del self.rooms[room.id]
