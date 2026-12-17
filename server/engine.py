"""Игровой движок «Умного дурака»: партия из нескольких конов, ход с подкидыванием.

Движок реализует полный свод правил из static/docs/RULES.pdf (RULES.md):
раздачу, козырь, заход/защиту/подкидывание/пас/забор, добор, выход игроков,
окончание кона, подсчёт очков с контрольной суммой и денежный расчёт партии.

Движок не зависит от сети: он лишь принимает валидированные действия и
возвращает состояние.  Боты (см. ai.py) работают через тот же интерфейс.
"""
from __future__ import annotations

import math
import random
import time

from .cards import (
    build_deck,
    beats as card_beats,
    card_points,
    rank_strength,
    SUIT_NAME_RU,
    SUIT_SYMBOL,
    rank_label,
)
from .cards import RANK_ORDER

PHASE_ATTACK = "attack"   # заход
PHASE_DEFEND = "defend"   # защита
PHASE_THROW = "throw"     # подкидывание
PHASE_BREAK = "break"     # кон окончен: ждём подтверждения следующего
PHASE_LINGER = "linger"   # ход окончен: последние карты висят, прежде чем покажем итоги кона
PHASE_FIRST = "first"     # первый ход первого кона: показываем младший козырь
FIRST_SECONDS = 3.0       # сколько карта висит у места, прежде чем ход начнётся
LINGER_SECONDS = 1.6      # пауза на последние карты кона перед таблицей результатов
PHASE_OVER = "over"       # кон/партия завершены

BREAK_SECONDS = 60.0      # сколько ждём подтверждения следующего кона

DECK_TOTAL_POINTS = 120   # очков в одной колоде по номиналам

# Подписи уровней бота для журнала партии (ключи — как в server/security.py)
BOT_LEVEL_LABELS = {
    "easy": "Простак",
    "normal": "Обычный",
    "hard": "Хитрец",
}


class GameError(Exception):
    """Нарушение правил или недопустимое действие."""


def card_str(card: dict) -> str:
    return f"{rank_label(card['rank'])}{SUIT_SYMBOL[card['suit']]}"


class DurakGame:
    def __init__(
        self,
        players: list[dict],
        deck_size: int = 36,
        num_decks: int = 1,
        num_rounds: int = 10,
        multiplier: int = 5,
        price: float = 10.0,
        seed: int | None = None,
        break_seconds: float = BREAK_SECONDS,
        throw_mode: str = "priority",
    ) -> None:
        self.n = len(players)
        if self.n < 2:
            raise GameError("Нужно минимум 2 игрока")
        if self.n > 8:
            raise GameError("Максимум 8 игроков за столом")
        self.players = [
            {"id": p["id"], "name": p["name"], "is_bot": bool(p.get("is_bot")),
             # место человека, за которое временно играет бот (обрыв соединения)
             "stand_in": bool(p.get("stand_in")),
             # сложность бота (easy/normal/hard); None — не задана
             "bot_level": p.get("bot_level")}
            for p in players
        ]
        # Параметры партии проверяем и здесь: движок не должен принимать
        # заведомо неверные значения даже в обход веб-слоя.
        if deck_size not in (36, 52):
            raise GameError("Колода бывает 36 или 52 карты")
        self.deck_size = int(deck_size)
        try:
            self.num_decks = int(num_decks)
            self.num_rounds = int(num_rounds)
            self.multiplier = int(multiplier)
            self.price = float(price)
        except (TypeError, ValueError, OverflowError):
            raise GameError("Недопустимые числовые настройки партии")
        if self.num_decks < 1:
            raise GameError("Число колод должно быть не меньше 1")
        total_cards = self.deck_size * self.num_decks
        if total_cards < 6 * self.n:
            raise GameError("Колод(ы) не хватает, чтобы раздать по 6 карт")
        if self.num_rounds < 1:
            raise GameError("Число конов должно быть не меньше 1")
        if self.multiplier < 1:
            raise GameError("Множитель штрафа Дурака не может быть меньше 1")
        if not math.isfinite(self.price) or self.price <= 0:
            raise GameError("Цена очка должна быть положительным конечным числом")
        try:
            self.break_seconds = float(break_seconds)
        except (TypeError, ValueError, OverflowError):
            raise GameError("Недопустимая пауза между конами")
        if not math.isfinite(self.break_seconds) or not 0 < self.break_seconds <= 600:
            raise GameError("Пауза между конами должна быть от 1 до 600 секунд")
        if throw_mode not in ("circle", "priority"):
            raise GameError("Режим подкидывания бывает «по кругу» или «с приоритетом заходящего»")
        self.throw_mode = throw_mode
        self.rng = random.Random(seed)

        self.scores = [0] * self.n
        self.leader = 0          # ведущий таблицу
        self.dealer = self.leader
        self.prev_durak: int | None = None
        self.round_no = 1
        self.round_results: list[dict] = []
        self.ready: set[int] = set()      # кто подтвердил следующий кон
        self.first_card: dict | None = None  # младший козырь, определивший первый ход
        self.first_started = 0.0             # когда карту показали (пауза, не подтверждение)
        self.break_started = 0.0
        self.linger_started = 0.0            # пауза перед итогами кона
        self.final_table: list[dict] = []    # карты последнего хода кона
        self.pending_durak: int | None = None
        self.finished = False
        self.balances: list[float] = []
        self.money: list[float] = []
        self.log: list[str] = []          # строки текущего кона
        self.game_log: list[str] = []     # весь журнал партии (для «Логов»)

        # шапка журнала на всю партию: кто за столом и каким уровнем играют боты
        self._log(self._lineup_text())
        self._start_round()

    # ------------------------------------------------------------------ #
    # порядок мест / помощники
    # ------------------------------------------------------------------ #
    def _cw(self, start: int) -> list[int]:
        return [(start + k) % self.n for k in range(self.n)]

    def _next_can_act(self, start: int, include_start: bool = False) -> int | None:
        rng = self._cw(start) if include_start else self._cw(start)[1:]
        for p in rng:
            if self.in_kon[p] and self.hands[p]:
                return p
        return None

    def _log(self, msg: str) -> None:
        self.log.append(msg)
        self.game_log.append(msg)
        if len(self.log) > 200:
            del self.log[: len(self.log) - 200]
        if len(self.game_log) > 5000:
            del self.game_log[: len(self.game_log) - 5000]

    def _lineup_text(self) -> str:
        """Состав стола с уровнями ботов — шапка журнала на всю партию."""
        parts = []
        for i, pl in enumerate(self.players):
            if pl.get("is_bot"):
                parts.append(f"{pl['name']} — бот, {self._level_label(i)}")
            elif pl.get("stand_in"):
                parts.append(f"{pl['name']} — офлайн, играет бот ({self._level_label(i)})")
            else:
                parts.append(f"{pl['name']} — человек")
        return "За столом: " + "; ".join(parts) + "."

    def name(self, p: int) -> str:
        return self.players[p]["name"]

    def _level_label(self, p: int) -> str:
        pl = self.players[p]
        lvl = pl.get("bot_level") or "normal"
        return BOT_LEVEL_LABELS.get(lvl, lvl)

    def _who(self, p: int) -> str:
        """Имя игрока для строк журнала: у бота в скобках его уровень,
        у отключившегося человека — пометка, что за него играет бот."""
        if p is None or not 0 <= p < self.n:
            return "неизвестный игрок"
        pl = self.players[p]
        nm = pl["name"]
        if pl.get("is_bot"):
            return f"{nm} ({self._level_label(p)})"
        if pl.get("stand_in"):
            return f"{nm} [бот: {self._level_label(p)}]"
        return nm

    def set_seat_state(self, p: int, is_bot: bool, bot_level: str | None = None,
                       stand_in: bool = False) -> None:
        """Синхронизировать место с комнатой и записать изменение в журнал.

        is_bot — место-бот; stand_in — место человека, за которое временно
        играет компьютер (соединение оборвалось); иначе — человек играет сам.
        """
        if not 0 <= p < self.n:
            return
        pl = self.players[p]
        was_bot = bool(pl.get("is_bot"))
        was_stand = bool(pl.get("stand_in"))
        old_lvl = pl.get("bot_level")
        new_play_bot = bool(is_bot) or bool(stand_in)
        new_lvl = (bot_level or "normal") if new_play_bot else None
        pl["is_bot"] = bool(is_bot)
        pl["stand_in"] = bool(stand_in)
        pl["bot_level"] = new_lvl
        if not new_play_bot:
            if was_bot:
                self._log(f"{pl['name']} снова играет сам (место человека).")
            elif was_stand:
                self._log(f"{pl['name']} вернулся за стол — снова играет сам.")
            return
        label = BOT_LEVEL_LABELS.get(new_lvl, new_lvl)
        if is_bot and not was_bot:
            self._log(f"{pl['name']} теперь под управлением компьютера ({label}).")
        elif is_bot and was_bot:
            if old_lvl != new_lvl:
                old_label = BOT_LEVEL_LABELS.get(old_lvl, old_lvl) if old_lvl else "не задан"
                self._log(f"Сложность {pl['name']}: {old_label} → {label}.")
        elif stand_in and not was_stand:
            self._log(f"{pl['name']} отключился — за его место играет бот ({label}).")
        elif stand_in and was_stand and old_lvl != new_lvl:
            old_label = BOT_LEVEL_LABELS.get(old_lvl, old_lvl) if old_lvl else "не задан"
            self._log(f"Бот за {pl['name']}: сложность {old_label} → {label}.")

    def _hand_ids(self, p: int) -> list[str]:
        return [c["id"] for c in self.hands[p]]

    def _card(self, p: int, cid: str) -> dict:
        for c in self.hands[p]:
            if c["id"] == cid:
                return c
        raise GameError("Такой карты нет на руке")

    def _pull(self, p: int, cid: str) -> dict:
        for i, c in enumerate(self.hands[p]):
            if c["id"] == cid:
                card = self.hands[p].pop(i)
                self._know_sync_after_play(p, card)
                return card
        raise GameError("Такой карты нет на руке")

    # ------------------------------------------------------------------ #
    # открытые карты на руках (карточный учёт для ботов)
    # ------------------------------------------------------------------ #
    # known_hands[p] — счётчик {масть: {достоинство: n}} карт, которые
    # доподлинно лежат на руке у p и это видели все:
    #   * открытый младший козырь (первый ход / после ничьей);
    #   * защитник засветил карты на столе и не отбился — забрал их в руку;
    #   * из колоды пришла открытая козырная карта (она лежала внизу).
    # Когда карта уходит с руки в игру, счётчик уменьшается, но не ниже
    # реального остатка: если у игрока было два одинаковых 6♠ (одна известная,
    # другая нет) и он походил одной, наблюдатель всё ещё знает, что вторая
    # 6♠ у него.
    def _known_init(self) -> None:
        self.known_hands: list[dict[tuple[str, str], int]] = [{} for _ in range(self.n)]

    def _know_add(self, p: int, cards: list[dict]) -> None:
        kh = getattr(self, "known_hands", None)
        if kh is None or not 0 <= p < len(kh):
            return
        d = kh[p]
        for c in cards:
            key = (c["suit"], c["rank"])
            d[key] = d.get(key, 0) + 1

    def _know_sync_after_play(self, p: int, card: dict) -> None:
        """Карта ``p`` ушла с руки: знать её больше нельзя, если таких не осталось."""
        kh = getattr(self, "known_hands", None)
        if kh is None or not 0 <= p < len(kh):
            return
        key = (card["suit"], card["rank"])
        d = kh[p]
        have = d.get(key, 0)
        if have <= 0:
            return
        left = sum(1 for c in self.hands[p] if (c["suit"], c["rank"]) == key)
        if have > left:
            if left:
                d[key] = left
            else:
                del d[key]

    def known_cards(self, p: int) -> list[dict]:
        """Известные карты на руке у ``p`` (для тестов и отладки)."""
        kh = getattr(self, "known_hands", None)
        if kh is None or not 0 <= p < len(kh):
            return []
        out: list[dict] = []
        for (suit, rank), n in kh[p].items():
            out.extend({"suit": suit, "rank": rank} for _ in range(n))
        return out

    @property
    def current(self) -> int | None:
        if self.finished or self.phase == PHASE_OVER:
            return None
        if self.phase == PHASE_ATTACK:
            return self.attacker
        if self.phase == PHASE_DEFEND:
            return self.defender
        if self.phase == PHASE_THROW:
            if not self.throw_order:
                return None
            return self.throw_order[self.throw_pos]
        return None

    def table_ranks(self) -> set[str]:
        ranks: set[str] = set()
        for slot in self.table:
            ranks.add(slot["attack"]["rank"])
            if slot["defense"]:
                ranks.add(slot["defense"]["rank"])
        return ranks

    def uncovered(self) -> list[dict]:
        return [slot["attack"] for slot in self.table if slot["defense"] is None]

    def _position_signature(self) -> tuple:
        """Полное состояние, определяющее дальнейшую игру (для детекта цикла)."""
        return (
            tuple(self.in_kon),
            self.attacker,
            self.defender,
            self.trump,
            tuple(c["id"] for c in self.deck),
            tuple(tuple(sorted(c["id"] for c in h)) for h in self.hands),
        )

    # ------------------------------------------------------------------ #
    # начало кона
    # ------------------------------------------------------------------ #
    def _start_round(self) -> None:
        self.deck = build_deck(self.deck_size, self.num_decks)
        self.rng.shuffle(self.deck)
        self.ready = set()
        self.break_started = 0.0
        self.hands: list[list[dict]] = [[] for _ in range(self.n)]
        self._known_init()
        self.bity: list[list[dict]] = [[] for _ in range(self.n)]
        self.table: list[dict] = []
        self.in_kon = [True] * self.n
        self.log = []
        # добор из колоды: клиенту нужно знать, кому и сколько карт пришло,
        # чтобы дорисовать полёт рубашек от колоды к местам игроков
        self.draws = []
        self.draw_seq = 0
        # защита от тупиковых конов: если стартовая позиция хода повторяется
        # (или ходов слишком много), кон объявляется ничьей, иначе партия
        # может зависнуть навсегда в эндшпиле из взаимно неотбиваемых карт.
        self._pos_seen: set = set()
        self.turn_count = 0

        # раздача по кругу, начиная слева от сдатчика
        order = self._cw((self.dealer + 1) % self.n)
        last_card = None
        last_owner = None
        for _ in range(6):
            for p in order:
                if self.deck:
                    c = self.deck.pop(0)
                    self.hands[p].append(c)
                    last_card = c
                    last_owner = p

        # козырь
        if self.deck:
            tc = self.deck.pop(0)
            self.trump_card = tc
            self.trump = tc["suit"]
            self.trump_owner = None
            self.deck.append(tc)  # кладётся под колоду, добирается последней
        else:
            self.trump_card = last_card
            self.trump = last_card["suit"]
            self.trump_owner = last_owner  # карта видна, известно у кого

        # первый ход: в первом коне и после ничьей его определяет младший козырь;
        # карта прошлого показа не должна «переехать» в обычный кон
        self.first_card = None
        if self.round_no == 1 or self.prev_durak is None:
            self.attacker = self._first_attacker_round1()
        else:
            self.attacker = self._next_can_act(self.dealer, include_start=False)
        self.defender = self._next_can_act(self.attacker, include_start=False)
        self.limit = len(self.hands[self.defender])
        self.throws_started = False
        self.throw_order = []
        self.throw_pos = 0
        self.pass_count = 0
        self.passed: set[int] = set()   # кто уже сказал «пас» в этом круге подкидывания
        self.last_thrower = None
        # кто последним забрал карты со стола: подсветка места «взял и пропустил»
        self.last_took = None
        # Открытые карты на руках: младший козырь (его показывают всем, если
        # объявлен первый ход), и последняя карта колоды, если она ушла на руку
        # при раздаче (колода кончилась раньше, чем раздали по 6).
        if self.first_card is not None:
            self._know_add(self.attacker, [self.first_card])
        if self.trump_owner is not None and self.trump_card is not None:
            self._know_add(self.trump_owner, [self.trump_card])

        # в первом коне право первого хода определяет младший козырь:
        # карту показываем всем и ждём подтверждения игроков
        announce = self.first_card is not None
        self.phase = PHASE_FIRST if announce else PHASE_ATTACK
        self.first_started = time.monotonic() if announce else 0.0
        self._log(
            f"Кон {self.round_no}. Козырь: {SUIT_SYMBOL[self.trump]} {SUIT_NAME_RU[self.trump]}. "
            f"Сдаёт: {self._who(self.dealer)}."
            + ("" if announce else f" Заходит: {self._who(self.attacker)}.")
        )
        if announce:
            self._log(
                f"Первый ход за {self._who(self.attacker)}: у него младший козырь "
                f"{card_str(self.first_card)}."
            )

    def _first_attacker_round1(self) -> int:
        best = None
        cands: list[int] = []
        best_card = None
        for p in range(self.n):
            tr = [(rank_strength(c["rank"]), c) for c in self.hands[p] if c["suit"] == self.trump]
            if tr:
                s, card = min(tr, key=lambda t: t[0])
                if best is None or s < best:
                    best, cands, best_card = s, [p], card
                elif s == best:
                    cands.append(p)
        self.first_card = best_card
        if best is None:
            return (self.dealer + 1) % self.n
        for p in self._cw((self.dealer + 1) % self.n):
            if p in cands:
                return p
        return (self.dealer + 1) % self.n

    def _start_turn(self, attacker: int) -> None:
        self.last_took = None
        self.attacker = attacker
        self.defender = self._next_can_act(attacker, include_start=False)
        self.table = []
        self.limit = len(self.hands[self.defender])
        self.phase = PHASE_ATTACK
        self.throws_started = False
        self.throw_order = []
        self.throw_pos = 0
        self.pass_count = 0
        self.passed = set()
        self.last_thrower = None
        self._log(f"\u2014 Новый ход. Заходит {self._who(attacker)}, защищается {self._who(self.defender)}.")
        # детект зависания: повтор стартовой позиции хода => тупик
        self.turn_count += 1
        sig = self._position_signature()
        if sig in self._pos_seen or self.turn_count > 4000:
            self._log("\u2014 Тупик: позиция повторилась или ходов слишком много. Кон \u2014 ничья.")
            self._finish_round(None, stalemate=True)
            return
        self._pos_seen.add(sig)

    # ------------------------------------------------------------------ #
    # пауза между конами
    # ------------------------------------------------------------------ #
    def _begin_break(self) -> None:
        """Кон окончен: не начинаем следующий, пока игроки не подтвердят."""
        self.phase = PHASE_BREAK
        self.ready = {i for i, pl in enumerate(self.players) if pl["is_bot"]}
        self.break_started = time.monotonic()
        if self.all_ready():
            # подтверждать некому (все места — боты): пауза не нужна
            self.start_pending_round()
            return
        self._log(f"Кон {self.round_no - 1} окончен. Следующий кон — после подтверждения игроков.")

    def mark_ready(self, p: int) -> None:
        if self.phase != PHASE_BREAK:
            return
        if not 0 <= p < self.n:
            return
        self.ready.add(p)
        if self.all_ready():
            self.start_pending_round()

    def all_ready(self) -> bool:
        """Готовы все, кого ждём: боты (и отключившиеся, за которых играет бот) — сразу."""
        return all(i in self.ready for i, pl in enumerate(self.players) if not pl["is_bot"])

    def first_left(self) -> float:
        if self.phase != PHASE_FIRST:
            return 0.0
        return max(0.0, FIRST_SECONDS - (time.monotonic() - self.first_started))

    def start_first_turn(self) -> None:
        """Показ младшего козыря кончился — начинаем первый ход."""
        if self.phase != PHASE_FIRST:
            return
        self.phase = PHASE_ATTACK
        self.first_started = 0.0
        self._log(f"Первый ход. Заходит {self._who(self.attacker)}, защищается {self._who(self.defender)}.")

    def waiting_names(self) -> list[str]:
        """Кого ещё ждём с подтверждением следующего кона."""
        return [pl["name"] for i, pl in enumerate(self.players)
                if not pl["is_bot"] and i not in self.ready]

    def break_left(self) -> float:
        if self.phase != PHASE_BREAK:
            return 0.0
        return max(0.0, self.break_seconds - (time.monotonic() - self.break_started))

    def start_pending_round(self) -> None:
        """Начать отложенный кон (все подтвердили или вышло время паузы)."""
        if self.finished or self.phase != PHASE_BREAK:
            return
        self._start_round()

    # ------------------------------------------------------------------ #
    # действия
    # ------------------------------------------------------------------ #
    def apply(self, p: int, action: dict) -> None:
        if self.finished:
            raise GameError("Партия завершена")
        if self.phase == PHASE_FIRST:
            raise GameError("Первый ход начнётся сам — младший козырь уже показан")
        if self.phase == PHASE_LINGER:
            raise GameError("Ход окончен: сейчас покажем итоги кона")
        if self.phase == PHASE_BREAK:
            if action.get("type") != "ready":
                raise GameError("Кон окончен: можно только подтвердить следующий")
            if not 0 <= p < self.n:
                raise GameError("Такого игрока нет за столом")
            self.mark_ready(p)
            return
        if p != self.current:
            raise GameError("Сейчас не ваш ход")
        t = action.get("type")
        if self.phase == PHASE_ATTACK and t == "attack":
            self._do_attack(p, action.get("cards", []))
        elif self.phase == PHASE_DEFEND and t == "defend":
            self._do_defend(p, action["attack"], action["card"])
        elif self.phase == PHASE_DEFEND and t == "take":
            self._do_take(p)
        elif self.phase == PHASE_THROW and t == "throw":
            self._do_throw(p, action.get("cards", []))
        elif self.phase == PHASE_THROW and t == "pass":
            self._do_pass(p)
        else:
            raise GameError("Недопустимое действие в текущей фазе")

    def _do_attack(self, p: int, ids: list[str]) -> None:
        if self.table:
            raise GameError("Заход возможен только по пустому столу")
        if not ids:
            raise GameError("Нужно выложить хотя бы одну карту")
        cards = [self._card(p, cid) for cid in ids]
        if len({c["rank"] for c in cards}) != 1:
            raise GameError("Карты захода должны быть одного достоинства")
        if len(cards) > self.limit:
            raise GameError("Нельзя выложить больше карт, чем на руке у защищающегося")
        for c in cards:
            self._pull(p, c["id"])
            self.table.append({"attack": c, "defense": None, "attack_by": p})
        self._log(f"{self._who(p)} заходит: " + ", ".join(card_str(c) for c in cards))
        self.phase = PHASE_DEFEND

    def _do_defend(self, p: int, attack_id: str, card_id: str) -> None:
        slot = None
        for s in self.table:
            if s["attack"]["id"] == attack_id and s["defense"] is None:
                slot = s
                break
        if slot is None:
            raise GameError("Эта карта атаки уже побита или отсутствует")
        card = self._card(p, card_id)
        if not card_beats(slot["attack"], card, self.trump):
            raise GameError("Эта карта не бьёт карту атаки")
        self._pull(p, card_id)
        slot["defense"] = card
        self._log(f"{self._who(p)} бьёт {card_str(slot['attack'])} -> {card_str(card)}")
        if not self.uncovered():
            self._defense_complete()

    def _do_take(self, p: int) -> None:
        self._end_turn("zabor")

    def _do_throw(self, p: int, ids: list[str]) -> None:
        if not ids:
            raise GameError("Нужно указать карты для подкидывания")
        cards = [self._card(p, cid) for cid in ids]
        if len({c["id"] for c in cards}) != len(cards):
            raise GameError("Карта указана дважды")
        # подкидывать можно карты разных достоинств — важно лишь, чтобы каждое
        # из них уже лежало на столе (кодекс, V.5)
        ranks = self.table_ranks()
        for c in cards:
            if c["rank"] not in ranks:
                raise GameError("Можно подкидывать только достоинства, которые есть на столе")
        if len(self.table) + len(cards) > self.limit:
            raise GameError("Превышен лимит карт атаки")
        for c in cards:
            self._pull(p, c["id"])
            self.table.append({"attack": c, "defense": None, "attack_by": p})
        self._log(f"{self._who(p)} подкидывает: " + ", ".join(card_str(c) for c in cards))
        self.last_thrower = p
        self.pass_count = 0
        self.phase = PHASE_DEFEND

    def _do_pass(self, p: int) -> None:
        if self.throw_mode == "priority":
            self.passed.add(p)
            nxt = self._priority_thrower()
            if nxt is None:
                self._log(f"{self._who(p)} — пас. Все сказали «пас».")
                self._end_turn("bito")
                return
            self._log(f"{self._who(p)} — пас.")
            self.throw_order = self._throw_candidates()
            self.throw_pos = self.throw_order.index(nxt)
            self.pass_count = len(self.passed)
            self.phase = PHASE_THROW
            return
        self.pass_count += 1
        order = [q for q in self._cw(self.attacker) if q != self.defender and self.hands[q]]
        if not order or self.pass_count >= len(order):
            self._log(f"{self._who(p)} — пас. Все сказали «пас».")
            self._end_turn("bito")
            return
        self._log(f"{self._who(p)} — пас.")
        self.throw_order = order
        cand = [q for q in self._cw(p)[1:] if q in order]
        self.throw_pos = order.index(cand[0]) if cand else 0
        self.phase = PHASE_THROW

    def _throw_candidates(self) -> list[int]:
        """Кто вообще может подкидывать в этом ходу: все, кроме защищающегося,
        у кого есть карты, по часовой стрелке от заходящего."""
        return [q for q in self._cw(self.attacker) if q != self.defender and self.hands[q]]

    def _priority_thrower(self) -> int | None:
        """Режим «с приоритетом заходящего»: право подкидывать получает первый
        по часовой стрелке от заходящего, кто ещё не сказал «пас»."""
        for q in self._throw_candidates():
            if q not in self.passed:
                return q
        return None

    def _defense_complete(self) -> None:
        # Право подкидывать переходит к другому игроку только по «пасу»
        # (правила, V): сказал «пас» — ход перешёл дальше по кругу. Пока игрок
        # не сказал «пас», после каждой отбитой карты он сам решает, добавить
        # ещё одну или закончить. Поэтому после отбоя право остаётся у того,
        # кто подкинул.
        if self.throw_mode == "priority":
            # после каждой покрытой карты право подкидывать заново получает
            # заходящий (а если он пасовал на этом шаге — следующий за ним)
            self.passed = set()
            nxt = self._priority_thrower()
            if nxt is None:
                self._end_turn("bito")
                return
            self.throw_order = self._throw_candidates()
            self.throw_pos = self.throw_order.index(nxt)
            self.pass_count = 0
            self.phase = PHASE_THROW
            return
        if not self.throws_started:
            self.throws_started = True
            self._next_thrower(after=None)
        else:
            self.phase = PHASE_THROW

    def _next_thrower(self, after: int | None) -> None:
        order = [q for q in self._cw(self.attacker) if q != self.defender and self.hands[q]]
        self.throw_order = order
        if not order:
            self._end_turn("bito")
            return
        if after is None:
            self.throw_pos = 0
        else:
            cand = [q for q in self._cw(after)[1:] if q in order]
            self.throw_pos = order.index(cand[0]) if cand else 0
        self.pass_count = 0
        self.phase = PHASE_THROW

    # ------------------------------------------------------------------ #
    # окончание хода
    # ------------------------------------------------------------------ #
    def _end_turn(self, result: str) -> None:
        cards = []
        for slot in self.table:
            cards.append(slot["attack"])
            if slot["defense"]:
                cards.append(slot["defense"])
        # последние карты кона: их надо показать ещё раз, уже после ухода в отбой
        final = [{"attack": dict(s["attack"]),
                  "defense": dict(s["defense"]) if s["defense"] else None,
                  "attack_by": s.get("attack_by")} for s in self.table]
        if result == "bito":
            self.bity[self.defender].extend(cards)
            self._log(f"{self._who(self.defender)} отбился.")
        else:
            self.hands[self.defender].extend(cards)
            # защитник засветил эти карты на столе и забрал их — теперь
            # всем известно, что они у него на руке
            self._know_add(self.defender, cards)
            self._log(f"{self._who(self.defender)} забирает карты со стола.")
        self.table = []

        self._draw()

        alive = [p for p in range(self.n) if self.in_kon[p] and self.hands[p]]
        if len(alive) <= 1:
            # не показываем итоги мгновенно: последняя пара должна повисеть на столе
            self._begin_linger(alive[0] if len(alive) == 1 else None, final)
            return

        if result == "bito":
            nxt = self._next_can_act(self.defender, include_start=True)
        else:
            nxt = self._next_can_act(self.defender, include_start=False)
        took = self.defender if result != "bito" else None
        self._start_turn(nxt)
        # «взял карты и пропустил ход» — метка живёт весь следующий ход
        self.last_took = took

    def _begin_linger(self, durak: int | None, final: list[dict]) -> None:
        self.phase = PHASE_LINGER
        self.linger_started = time.monotonic()
        self.final_table = final
        self.pending_durak = durak

    def linger_left(self) -> float:
        if self.phase != PHASE_LINGER:
            return 0.0
        return max(0.0, LINGER_SECONDS - (time.monotonic() - self.linger_started))

    def finish_linger(self) -> None:
        """Пауза кончилась — подводим итоги кона."""
        if self.phase != PHASE_LINGER:
            return
        durak = self.pending_durak
        self.final_table = []
        self.pending_durak = None
        self.linger_started = 0.0
        self._finish_round(durak)

    def _draw(self) -> None:
        order = [q for q in self._cw(self.attacker) if q != self.defender] + [self.defender]
        taken = []
        for p in order:
            got = 0
            while len(self.hands[p]) < 6 and self.deck:
                c = self.deck.pop(0)
                self.hands[p].append(c)
                # открытый козырь (лежал внизу колоды) пришёл на руку — его все видели
                if self.trump_card is not None and c["id"] == self.trump_card["id"]:
                    self._know_add(p, [c])
                got += 1
            if got:
                taken.append({"player": p, "count": got})
        if taken:
            self.draws = taken
            self.draw_seq += 1
        if not self.deck:
            for p in range(self.n):
                if self.in_kon[p] and not self.hands[p]:
                    self.in_kon[p] = False
                    self._log(f"{self._who(p)} вышел из кона.")

    def _finish_round(self, durak: int | None, stalemate: bool = False) -> None:
        bita_sums = [sum(card_points(c) for c in self.bity[p]) for p in range(self.n)]
        expected = DECK_TOTAL_POINTS * self.num_decks
        delta = [0] * self.n
        if durak is not None:
            hand_value = sum(card_points(c) for c in self.hands[durak])
            control = sum(bita_sums) + hand_value
            for p in range(self.n):
                delta[p] = bita_sums[p]
            delta[durak] = bita_sums[durak] - hand_value * self.multiplier
            self._log(
                f"Кон {self.round_no} окончен. Дурак: {self._who(durak)}. "
                f"Контроль: {control}/{expected}."
            )
        else:
            # ничья, в том числе тупиковая (все карты на руках — «мёртвые»)
            control = sum(bita_sums)
            if stalemate:
                control += sum(card_points(c) for h in self.hands for c in h)
            for p in range(self.n):
                delta[p] = bita_sums[p]
            label = "ничья (тупик)" if stalemate else "ничья"
            self._log(f"Кон {self.round_no} окончен: {label}. Контроль: {control}/{expected}.")
        if control != expected:
            self._log(f"!! ВНИМАНИЕ: контрольная сумма {control} != {expected}")

        for p in range(self.n):
            self.scores[p] += delta[p]
        self.round_results.append(
            {
                "round": self.round_no,
                "durak": durak,
                "durak_name": self.name(durak) if durak is not None else None,
                # карты, оставшиеся у Дурака на руке: за них начислен штраф,
                # и их видно в итогах кона
                "durak_hand": [dict(c) for c in self.hands[durak]] if durak is not None else [],
                "durak_hand_points": hand_value if durak is not None else 0,
                "bita": bita_sums,
                "delta": list(delta),
                "control": control,
                "expected": expected,
                "scores": list(self.scores),
            }
        )
        self.prev_durak = durak
        self.round_no += 1
        if self.round_no > self.num_rounds:
            self._finish_game()
        else:
            # ведущего в компьютерной игре нет: при ничьей сдаёт тот же игрок,
            # а первый ход снова определяет младший козырь (кодекс, IV.2/IV.4)
            self.dealer = durak if durak is not None else self.dealer
            # следующий кон не начинается сам: ждём игроков (или таймаут)
            self._begin_break()

    def _finish_game(self) -> None:
        self.finished = True
        self.phase = PHASE_OVER
        total = sum(self.scores)
        avg = total / self.n
        self.balances = [self.scores[p] - avg for p in range(self.n)]
        self.money = [round(self.balances[p] * self.price, 2) for p in range(self.n)]
        # гасим остаток округления, чтобы сумма платежей равнялась сумме получений
        residual = round(sum(self.money), 2)
        if residual != 0:
            idx = max(range(self.n), key=lambda i: abs(self.balances[i]))
            self.money[idx] = round(self.money[idx] - residual, 2)
        self._log("Партия завершена!")

    # ------------------------------------------------------------------ #
    # представление состояния
    # ------------------------------------------------------------------ #
    def legal(self, p: int) -> dict:
        la: dict = {"phase": self.phase}
        if self.finished:
            return la
        if self.phase == PHASE_FIRST:
            return la
        if self.phase == PHASE_BREAK:
            la["ready"] = {"can_ready": p not in self.ready, "waiting": self.waiting_names()}
            return la
        if p != self.current:
            return la
        if self.phase == PHASE_ATTACK:
            ranks: dict[str, list[str]] = {}
            for c in self.hands[p]:
                ranks.setdefault(c["rank"], []).append(c["id"])
            la["attack"] = {"ranks": ranks, "max": self.limit}
        elif self.phase == PHASE_DEFEND:
            opts = []
            for slot in self.table:
                if slot["defense"] is None:
                    cards = [c["id"] for c in self.hands[p] if card_beats(slot["attack"], c, self.trump)]
                    opts.append({"attack": slot["attack"]["id"], "cards": cards})
            la["defend"] = {"options": opts, "can_take": True}
        elif self.phase == PHASE_THROW:
            tr = self.table_ranks()
            max_add = self.limit - len(self.table)
            ranks = {}
            if max_add > 0:
                for c in self.hands[p]:
                    if c["rank"] in tr:
                        ranks.setdefault(c["rank"], []).append(c["id"])
            la["throw"] = {"ranks": ranks, "max": max_add, "can_pass": True}
        return la

    def view(self, p: int) -> dict:
        players = []
        for i, pl in enumerate(self.players):
            players.append(
                {
                    "name": pl["name"],
                    "is_bot": pl["is_bot"],
                    "bot_level": pl.get("bot_level"),
                    "connected": pl.get("connected", True),
                    "hand_count": len(self.hands[i]),
                    "bita_count": sum(card_points(c) for c in self.bity[i]),
                    "bita_cards": len(self.bity[i]),
                    "score": self.scores[i],
                    "in_kon": self.in_kon[i],
                    "is_attacker": i == self.attacker,
                    "is_defender": i == self.defender,
                    "is_current": i == self.current,
                }
            )
        table = [
            {
                "attack": slot["attack"],
                "defense": slot["defense"],
                # кто выложил карту атаки: по ней анимация летит от нужного места
                "by": slot.get("attack_by"),
            }
            for slot in (self.final_table if self.phase == PHASE_LINGER else self.table)
        ]
        return {
            "type": "state",
            "you": p,
            "round_no": self.round_no - 1 if self.phase == PHASE_BREAK else min(self.round_no, self.num_rounds),
            "num_rounds": self.num_rounds,
            "players": players,
            "hand": self.hands[p] if not self.finished else [],
            "table": table,
            "deck_count": len(self.deck),
            # сколько карт и кто добрал в этом состоянии (для анимации добора)
            "draws": self.draws,
            "draw_seq": self.draw_seq,
            "trump": self.trump,
            "trump_card": self.trump_card,
            "trump_owner": self.trump_owner,
            "phase": self.phase,
            "break_left": round(self.break_left(), 1) if self.phase == PHASE_BREAK else 0,
            "ready": sorted(self.ready),
            "waiting": self.waiting_names() if self.phase == PHASE_BREAK else [],
            "current": self.current,
            "attacker": self.attacker,
            "defender": self.defender,
            # серый абрис: взял карты и пропустил ход; синий: подкидывает сейчас
            "took": self.last_took,
            "thrower": self.current if self.phase == PHASE_THROW else None,
            "throw_mode": self.throw_mode,
            "first_move": (
                {"player": self.attacker, "card": self.first_card}
                if self.phase == PHASE_FIRST and self.first_card
                else None
            ),
            "first_left": round(self.first_left(), 1) if self.phase == PHASE_FIRST else 0,
            "linger_left": round(self.linger_left(), 1) if self.phase == PHASE_LINGER else 0,
            "limit": self.limit,
            "attack_count": len(self.table),
            "table_ranks": sorted(self.table_ranks(), key=rank_strength),
            "legal": self.legal(p),
            "log": self.log[-40:],
            "game_log": self.game_log[-400:],
            "finished": self.finished,
            "round_results": self.round_results,
            "balances": self.balances,
            "money": self.money,
            "multiplier": self.multiplier,
            "price": self.price,
            "deck_size": self.deck_size,
            "num_decks": self.num_decks,
        }
