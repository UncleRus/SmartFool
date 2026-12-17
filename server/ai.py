"""Компьютерные игроки «Умного дурака»: три уровня сложности.

Уровни задаются настройкой стола и могут различаться для разных мест за
одним столом:

* ``easy`` («Простак») — играет просто: выбирает карты по достоинству, не
  считает очки и не бережёт козыри; годится для «компании дебилов»;
* ``normal`` («Обычный») — учитывает очки, козыри и ценность карт, целиком
  оценивает защиту (хватит ли карт покрыть все открытые карты) и выбирает
  лучшее покрытие по стоимости; пока колода не опустела, при подкидывании
  не отдаёт в биту очки и козыри, если есть «пустые» некозыри;
* ``hard`` («Хитрец») — перебирает допустимые ходы и разыгрывает кон в
  нескольких правдоподобных раздачах скрытых карт; оценивает ход по
  ожидаемому изменению своего баланса (свой выигрыш минус средний за стол),
  поэтому в эндшпиле осмысленно «напихивает» очки тому, кто идёт в Дураки,
  если это ему выгодно, и не делает этого себе в убыток.

  Пока в колоде больше ``DEBUT_FRACTION`` (15%) от общего числа карт, «Хитрец» **не заходит** дорогими
  картами (очки и козыри), если на руке есть «безопасные» достоинства —
  некозыри без очков: дорогой заход в дебюте лишь дёшево отдаёт сильную
  карту. Подкидывание «Хитрец» оценивает разыгрыванием вариантов: очки и
  козыри в биту бывают и подарком, и выгодным сбросом — решает оценка.
  В эндшпиле ограничение на заход снимается.

Общее для всех уровней: бот сначала проверяет, можно ли покрыть *все*
открытые карты атаки разными картами, и только если можно — начинает
крыть; иначе сразу забирает, не засвечивая карты.
"""
from __future__ import annotations

import copy
import os
import random
import time

from .cards import (
    beats as card_beats,
    build_deck,
    card_points,
    rank_strength,
)
from .engine import (
    DurakGame,
    GameError,
    PHASE_ATTACK,
    PHASE_BREAK,
    PHASE_DEFEND,
    PHASE_FIRST,
    PHASE_LINGER,
    PHASE_THROW,
)

from .security import BOT_LEVELS, DEFAULT_BOT_LEVEL

LEVEL_LABELS = {
    "easy": "Простак",
    "normal": "Обычный",
    "hard": "Хитрец",
}

# Бюджет раздумий «Хитреца» на один ход, секунд (можно задать окружением).
HARD_BUDGET = float(os.environ.get("DURAK_BOT_BUDGET", "0.30"))
HARD_WORLDS = int(os.environ.get("DURAK_BOT_WORLDS", "10"))

# «Дебют»: доля колоды, пока в ней больше этой доли — карты с очками и козыри
# в заход не идут (для «Обычного» — и в подкидывание): подкинутая карта уходит
# в биту отбившегося, а дорогой заход в начале партии лишь отдаёт сопернику
# сильную карту дёшево. Доля от общего числа карт (deck_size * num_decks),
# поэтому порог одинаков по смыслу для 36 и 52 карт и для нескольких колод:
# 15% — это 5 карт в колоде 36, 7 карт в 52 и 10 в двух по 36.
# В эндшпиле (колода почти пуста) ограничение снято: там очки осмысленно
# «напихивать» тому, кто идёт в Дураки.
DEBUT_FRACTION = 0.15


def _costly_card(game: DurakGame, card: dict) -> bool:
    """Карта с очками или козырь — в дебюте такие не подкидывают и не заводят."""
    return card["suit"] == game.trump or card_points(card) > 0


def _in_debut(game: DurakGame) -> bool:
    total = game.deck_size * game.num_decks
    return len(game.deck) > total * DEBUT_FRACTION


def clean_bot_level(value, default: str = DEFAULT_BOT_LEVEL) -> str:
    value = str(value if value is not None else "").strip().lower()
    return value if value in BOT_LEVELS else default


# --------------------------------------------------------------------------- #
# публичная точка входа
# --------------------------------------------------------------------------- #
def bot_choose(game: DurakGame, p: int, level: str = DEFAULT_BOT_LEVEL):
    """Вернуть следующее действие бота или None."""
    if game.finished or game.current != p:
        return None
    level = clean_bot_level(level)
    try:
        if level == "easy":
            return _easy_choose(game, p)
        if level == "hard":
            return _hard_choose(game, p)
        return _normal_choose(game, p)
    except Exception:  # noqa: BLE001 - бот не должен ронять партию
        return _fallback_action(game, p)


def _fallback_action(game: DurakGame, p: int):
    """Действие «хоть что-нибудь допустимое» на случай сбоя эвристики."""
    if game.phase == PHASE_ATTACK:
        hand = game.hands[p]
        if not hand:
            return None
        return {"type": "attack", "cards": [hand[0]["id"]]}
    if game.phase == PHASE_DEFEND:
        return {"type": "take"}
    if game.phase == PHASE_THROW:
        return {"type": "pass"}
    return None


# --------------------------------------------------------------------------- #
# общие помощники
# --------------------------------------------------------------------------- #
def _is_trump(game: DurakGame, card: dict) -> int:
    return 1 if card["suit"] == game.trump else 0


def _uncovered(game: DurakGame) -> list[dict]:
    return [slot["attack"] for slot in game.table if slot["defense"] is None]


def _cover_plan(game: DurakGame, hand: list[dict], uncovered: list[dict], cost):
    """Подобрать на каждую открытую карту атаки свою бьющую карту из руки.

    ``cost(attack, card)`` — стоимость использования карты. Возвращает
    список пар ``(attack_id, card_id)`` минимальной суммарной стоимости или
    ``None``, если покрыть все открытые карты разными картами нельзя.
    """
    if not uncovered:
        return []
    options: list[tuple[dict, list[tuple[float, dict]]]] = []
    for a in uncovered:
        beaters = [(cost(a, c), c) for c in hand if card_beats(a, c, game.trump)]
        if not beaters:
            return None
        beaters.sort(key=lambda item: item[0])
        options.append((a, beaters))
    # карты с наименьшим выбором назначаем первыми; выгодные — вперёд
    options.sort(key=lambda item: (len(item[1]), item[1][0][0]))
    used: set[str] = set()
    plan: list[tuple[str, str]] = []
    best: list[tuple[float, list[tuple[str, str]]]] | None = None

    def dfs(i: int, total: float) -> None:
        nonlocal best
        if best is not None and total >= best[0]:
            return
        if i == len(options):
            if best is None or total < best[0]:
                best = (total, list(plan))
            return
        attack, beaters = options[i]
        for c_cost, card in beaters:
            if card["id"] in used:
                continue
            used.add(card["id"])
            plan.append((attack["id"], card["id"]))
            dfs(i + 1, total + c_cost)
            plan.pop()
            used.discard(card["id"])

    dfs(0, 0.0)
    return best[1] if best is not None else None


# --------------------------------------------------------------------------- #
# «Простак» (easy): просто и без расчёта очков
# --------------------------------------------------------------------------- #
def _easy_choose(game: DurakGame, p: int):
    if game.phase == PHASE_ATTACK:
        hand = game.hands[p]
        if not hand:
            return None
        # самая младшая карта (козырь тоже не жалеет), все её копии
        rank = min({c["rank"] for c in hand}, key=rank_strength)
        cards = [c for c in hand if c["rank"] == rank][: max(1, game.limit)]
        return {"type": "attack", "cards": [c["id"] for c in cards]}
    if game.phase == PHASE_DEFEND:
        hand = game.hands[p]
        uncovered = _uncovered(game)
        # простак крыть не умеет: берёт самую младшую подходящую карту,
        # но козырь всё же бережёт больше, чем любую некозырную
        plan = _cover_plan(game, hand, uncovered,
                           lambda a, c: rank_strength(c["rank"]) + _is_trump(game, c) * 20.0)
        if plan is None:
            return {"type": "take"}
        attack_id, card_id = plan[0]
        return {"type": "defend", "attack": attack_id, "card": card_id}
    if game.phase == PHASE_THROW:
        max_add = game.limit - len(game.table)
        if max_add <= 0:
            return {"type": "pass"}
        allowed = game.table_ranks()
        cards = [c for c in game.hands[p] if c["rank"] in allowed][:max_add]
        if not cards:
            return {"type": "pass"}
        return {"type": "throw", "cards": [c["id"] for c in cards]}
    return None


# --------------------------------------------------------------------------- #
# «Обычный» (normal): очки, козыри, полное покрытие защиты
# --------------------------------------------------------------------------- #
def _defend_cost(game: DurakGame, attack: dict, card: dict) -> float:
    """Насколько невыгодно крыть ``attack`` картой ``card`` (меньше — лучше).

    Козыри бережём. Некозырь с очками (туз, десятка) крыть выгодно: все карты
    стола уходят в биту отбившегося, и очки карты сразу становятся его
    очками, поэтому такие карты предпочтительнее «пустых» при прочих равных.
    """
    if card["suit"] == game.trump:
        return 100.0 + rank_strength(card["rank"]) * 2.0 - card_points(card) * 0.4
    return rank_strength(card["rank"]) * 0.6 - card_points(card) * 3.0


def _attack_key(game: DurakGame, cards: list[dict]):
    """Предпочтение захода: сначала младшие некозыри, очки — потом.

    Раньше «Обычный» шёл «пустыми» картами в любом порядке старшинства; на
    практике выгоднее сбрасывать младшие некозыри (защитник кроет их
    дешёвыми картами и сам тратит руку), а очковые карты и козыри беречь.
    Замер: против «Простака» баланс +40 -> +92, против «Хитреца» -216 -> -138.
    """
    pts = card_points(cards[0])
    trump_frac = sum(_is_trump(game, c) for c in cards) / len(cards)
    return (1 if trump_frac > 0 else 0, rank_strength(cards[0]["rank"]), pts, -len(cards))


def _normal_attack(game: DurakGame, p: int):
    hand = game.hands[p]
    if not hand:
        return None
    by: dict[str, list[dict]] = {}
    for c in hand:
        by.setdefault(c["rank"], []).append(c)
    rank = min(by, key=lambda r: _attack_key(game, by[r]))
    cards = sorted(by[rank], key=lambda c: _is_trump(game, c))
    cards = cards[: max(1, game.limit)]
    return {"type": "attack", "cards": [c["id"] for c in cards]}


def _normal_defend(game: DurakGame, p: int):
    hand = game.hands[p]
    uncovered = _uncovered(game)
    plan = _cover_plan(game, hand, uncovered, lambda a, c: _defend_cost(game, a, c))
    if plan is None:
        # Покрыть всё нельзя — сразу забираем, не открывая ни одной карты
        return {"type": "take"}
    attack_id, card_id = plan[0]
    return {"type": "defend", "attack": attack_id, "card": card_id}


def _normal_throw(game: DurakGame, p: int):
    max_add = game.limit - len(game.table)
    if max_add <= 0:
        return {"type": "pass"}
    allowed = game.table_ranks()
    # Сбрасывать карты из руки выгодно, поэтому подкидываем всё допустимое.
    # Но пока колода не опустела, очки и козыри в биту отбившегося — подарок
    # сопернику: в дебюте подкидываем только «пустые» некозыри, а если их
    # нет — пасуем. В эндшпиле ограничение снято.
    cands = [c for c in game.hands[p] if c["rank"] in allowed]
    if game.deck and _in_debut(game):
        cands = [c for c in cands if not _costly_card(game, c)]
    if not cands:
        return {"type": "pass"}
    cands.sort(key=lambda c: (_is_trump(game, c), card_points(c) > 0, rank_strength(c["rank"])))
    return {"type": "throw", "cards": [c["id"] for c in cands[:max_add]]}


def _normal_choose(game: DurakGame, p: int):
    if game.phase == PHASE_ATTACK:
        return _normal_attack(game, p)
    if game.phase == PHASE_DEFEND:
        return _normal_defend(game, p)
    if game.phase == PHASE_THROW:
        return _normal_throw(game, p)
    return None


# --------------------------------------------------------------------------- #
# «Хитрец» (hard): перебор ходов по правдоподобным раздачам
# --------------------------------------------------------------------------- #
def _hard_candidates(game: DurakGame, p: int) -> list[dict]:
    if game.phase == PHASE_ATTACK:
        hand = game.hands[p]
        by: dict[str, list[dict]] = {}
        for c in hand:
            by.setdefault(c["rank"], []).append(c)
        ranks = sorted(by, key=lambda r: _attack_key(game, by[r]))
        # В дебюте «Хитрец» не заходит дорогими картами (очки и козыри):
        # перебор идёт только по «безопасным» достоинствам, если они есть.
        # Замер в дуэли с «Обычным»: дорогих ранних заходов 449 из 1723 ->
        # 253 из 1402; сила «Хитреца» при этом в пределах разброса выборки.
        if game.deck and _in_debut(game):
            safe_ranks = [r for r in ranks
                          if all(not _costly_card(game, c) for c in by[r])]
            if safe_ranks:
                ranks = safe_ranks
        out: list[dict] = []
        # по одной карте каждого достоинства (все четыре масти — разные
        # последствия) и все копии достоинства разом
        seen: set[tuple[str, str]] = set()
        for rank in ranks:
            cards = sorted(by[rank], key=lambda c: _is_trump(game, c))
            lim = min(game.limit, len(cards))
            if lim <= 0:
                continue
            for c in cards:
                key = (c["suit"], c["rank"])
                if key in seen:
                    continue
                seen.add(key)
                out.append({"type": "attack", "cards": [c["id"]]})
            if lim > 1:
                out.append({"type": "attack", "cards": [c["id"] for c in cards[:lim]]})
        return out
    if game.phase == PHASE_DEFEND:
        hand = game.hands[p]
        uncovered = _uncovered(game)
        out: list[dict] = []
        # Сначала оцениваем, можно ли покрыть все открытые карты разными
        # картами. Если нельзя — сразу забираем и не засвечиваем карты.
        # Если можно — берём только покрытия, после которых оставшиеся
        # открытые карты всё ещё можно покрыть: решение «крыть» не должно
        # превращаться в «крыл половину и взял». «Взять» в этом случае не
        # кандидат вовсе: бот, который может покрыть всё, обязан крыть, а не
        # выбирать между покрытием и забором (жалоба m12952).
        plan = _cover_plan(game, hand, uncovered,
                           lambda a, c: _defend_cost(game, a, c))
        if plan is None:
            return [{"type": "take"}]
        for a in uncovered:
            rest = [x for x in uncovered if x["id"] != a["id"]]
            beaters = [c for c in hand if card_beats(a, c, game.trump)]
            uniq: list[dict] = []
            for c in sorted(beaters, key=lambda c: _defend_cost(game, a, c)):
                key = (c["suit"], c["rank"])
                if any((u["suit"], u["rank"]) == key for u in uniq):
                    continue
                left = [x for x in hand if x["id"] != c["id"]]
                if rest and _cover_plan(game, left, rest,
                                        lambda x, y: _defend_cost(game, x, y)) is None:
                    continue
                uniq.append(c)
            for c in uniq[:3]:
                out.append({"type": "defend", "attack": a["id"], "card": c["id"]})
        if len(out) == 1:
            # страховка: план есть, но ни одно покрытие не прошло проверку
            attack_id, card_id = plan[0]
            out.append({"type": "defend", "attack": attack_id, "card": card_id})
        return out
    if game.phase == PHASE_THROW:
        max_add = game.limit - len(game.table)
        out: list[dict] = [{"type": "pass"}]
        if max_add <= 0:
            return out
        allowed = game.table_ranks()
        cands = [c for c in game.hands[p] if c["rank"] in allowed]
        if not cands:
            return out
        # Подкидывать можно и карты с очками, и козыри: «Хитрец» оценивает
        # каждый вариант разыгрыванием кона, и сброс карты из руки (и шанс
        # «напихнуть» Дураку) часто перевешивает. Оцениваем каждый вариант
        # отдельно: по одной карте каждого вида и все разом.
        seen: set[tuple[str, str]] = set()
        for c in sorted(cands, key=lambda c: (_is_trump(game, c), card_points(c), rank_strength(c["rank"]))):
            key = (c["suit"], c["rank"])
            if key in seen:
                continue
            seen.add(key)
            out.append({"type": "throw", "cards": [c["id"]]})
        if len(cands) > 1:
            out.append({"type": "throw", "cards": [c["id"] for c in cands[:max_add]]})
        return out
    return []


def _known_hand_cards(game: DurakGame, q: int) -> list[dict]:
    """Карты, которые, по учёту движка, точно лежат на руке у ``q``."""
    kh = getattr(game, "known_hands", None)
    if not kh or not 0 <= q < len(kh):
        return []
    out: list[dict] = []
    for (suit, rank), n in sorted(kh[q].items()):
        for i in range(n):
            # id нужен, чтобы карта участвовала в разыгрывании мира как обычная
            out.append({"suit": suit, "rank": rank, "id": f"known-{q}-{suit}{rank}-{i}"})
    return out


def _unseen_pool(game: DurakGame, p: int) -> tuple[list[dict], dict | None]:
    """Карты, место которых неизвестно: всё, что не открыто на руках и не вышло.

    Возвращает (пул, открытый козырь-внизу-колоды-или-None). Учитывает
    открытые карты на руках у всех мест (``game.known_hands``).
    """
    all_cards = build_deck(game.deck_size, game.num_decks)
    known: set[str] = set()
    for c in game.hands[p]:
        known.add(c["id"])
    for slot in game.table:
        known.add(slot["attack"]["id"])
        if slot.get("defense"):
            known.add(slot["defense"]["id"])
    for pile in game.bity:
        for c in pile:
            known.add(c["id"])
    # открытые карты на руках у других: убираем из пула по масти/достоинству
    known_keys: dict[tuple[str, str], int] = {}
    for q in range(game.n):
        if q == p:
            continue
        for c in _known_hand_cards(game, q):
            k = (c["suit"], c["rank"])
            known_keys[k] = known_keys.get(k, 0) + 1
    # открытый козырь в колоде (внизу) — тоже известен
    deck_count = len(game.deck)
    bottom: dict | None = None
    if deck_count > 0 and game.trump_card is not None:
        bottom = next((c for c in all_cards
                       if c["id"] == game.trump_card["id"] and c["id"] not in known), None)
    pool: list[dict] = []
    taken: dict[tuple[str, str], int] = {}
    for c in all_cards:
        if c["id"] in known:
            continue
        if bottom is not None and c["id"] == bottom["id"]:
            # открытый козырь внизу колоды не может быть «известной картой на руке»
            continue
        k = (c["suit"], c["rank"])
        # этот экземпляр может быть одним из «известных» на руках
        if taken.get(k, 0) < known_keys.get(k, 0):
            taken[k] = taken.get(k, 0) + 1
            continue
        pool.append(c)
    if bottom is not None:
        pool = [c for c in pool if c["id"] != bottom["id"]]
    return pool, bottom


def _sample_worlds(game: DurakGame, p: int, count: int) -> list[DurakGame]:
    """Несколько правдоподобных раздач скрытых карт (детерминация).

    Открытые карты (``known_hands``: засвеченные в защите и взятые со стола,
    показанный младший козырь, открытый козырь из колоды) кладутся на руку
    тому, кто их засветил; остальные карты случайно раскладываются по рукам
    и колоде в соответствии с числом карт.
    """
    rng = random.Random()
    pool, bottom = _unseen_pool(game, p)
    deck_count = len(game.deck)
    count_by_player = {q: len(game.hands[q]) for q in range(game.n) if q != p}
    known_by_player = {q: _known_hand_cards(game, q) for q in count_by_player}
    deck_n = deck_count - (1 if bottom is not None else 0)
    # известные карты уже лежат на руках (они не в пуле) — в пуле остаются
    # только неизвестные доборы и колода
    unknown_slots = sum(max(0, count_by_player[q] - len(known_by_player[q]))
                        for q in count_by_player)
    need = unknown_slots + deck_n
    if need != len(pool) or need < 0:
        return []
    worlds: list[DurakGame] = []
    for _ in range(count):
        pool = list(pool)
        rng.shuffle(pool)
        w = copy.deepcopy(game)
        w.deck = pool[:deck_n] + ([bottom] if bottom is not None else [])
        rest = pool[deck_n:]
        pos = 0
        for q, cnt in count_by_player.items():
            kn = known_by_player[q]
            hand = [dict(c) for c in kn[:cnt]]
            # добравшиеся карты из пула — в случайном порядке
            add = cnt - len(hand)
            hand.extend(rest[pos: pos + add])
            pos += add
            w.hands[q] = hand
        worlds.append(w)
    return worlds


def _rollout_value(world: DurakGame, p: int, action: dict) -> float | None:
    """Разыграть кон после ``action`` и оценить изменение баланса ``p``."""
    g = copy.deepcopy(world)
    start = len(g.round_results)
    try:
        g.apply(p, action)
    except GameError:
        return None
    guard = 0
    while len(g.round_results) == start and not g.finished:
        guard += 1
        if guard > 4000:
            return None
        if g.phase == PHASE_LINGER:
            g.finish_linger()
            continue
        if g.phase == PHASE_FIRST:
            g.start_first_turn()
            continue
        if g.phase == PHASE_BREAK:
            break
        q = g.current
        if q is None:
            break
        act = _normal_choose(g, q)
        if act is None:
            break
        try:
            g.apply(q, act)
        except GameError:
            fb = _fallback_action(g, q)
            if fb is None:
                break
            try:
                g.apply(q, fb)
            except GameError:
                break
    if len(g.round_results) == start:
        return None
    delta = g.round_results[-1]["delta"]
    return float(delta[p]) - sum(delta) / g.n


def _hard_choose(game: DurakGame, p: int):
    cands = _hard_candidates(game, p)
    if not cands:
        return _fallback_action(game, p)
    if len(cands) == 1:
        return cands[0]
    worlds = _sample_worlds(game, p, HARD_WORLDS)
    if not worlds:
        return _normal_choose(game, p)
    budget = max(0.01, HARD_BUDGET)
    deadline = time.monotonic() + budget
    totals = [0.0] * len(cands)
    counts = [0] * len(cands)
    for wi, world in enumerate(worlds):
        for i, act in enumerate(cands):
            val = _rollout_value(world, p, act)
            if val is not None:
                totals[i] += val
                counts[i] += 1
        if wi >= 1 and time.monotonic() >= deadline:
            break
    # если ни один вариант не удалось оценить — берём «обычное» решение
    if not any(counts):
        return _normal_choose(game, p)
    best_i = max(range(len(cands)),
                 key=lambda i: (totals[i] / counts[i]) if counts[i] else float("-inf"))
    return cands[best_i]
