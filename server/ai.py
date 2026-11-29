"""Компьютерный игрок «Умного дурака».

Стратегия жадная, но осмысленная:
* в заход и в подкидывание бот стремится сбрасывать некозырьные карты без
  очков — они не приносят защищающемуся очков, если тот отобьётся, и мешают
  ему, если он не сможет бить;
* в подкидывание бот добавляет только «пустые» карты (2..9), потому что на
  успешном отбое все карты со стола уходят в биту защищающегося;
* в защите бот бьёт самой дешёвой подходящей картой (сначала некозырем,
  затем меньшим по старшинству), а если побить нечем — забирает.
"""
from __future__ import annotations

from .cards import card_points, rank_strength
from .engine import (
    DurakGame,
    PHASE_ATTACK,
    PHASE_DEFEND,
    PHASE_THROW,
)


def _is_trump(game: DurakGame, card: dict) -> int:
    return 1 if card["suit"] == game.trump else 0


def bot_choose(game: DurakGame, p: int):
    """Вернуть следующее действие бота или None."""
    if game.finished or game.current != p:
        return None
    if game.phase == PHASE_ATTACK:
        return _choose_attack(game, p)
    if game.phase == PHASE_DEFEND:
        return _choose_defend(game, p)
    if game.phase == PHASE_THROW:
        return _choose_throw(game, p)
    return None


def _choose_attack(game: DurakGame, p: int):
    hand = game.hands[p]
    if not hand:
        return None
    # группируем по достоинству
    by_rank: dict[str, list[dict]] = {}
    for c in hand:
        by_rank.setdefault(c["rank"], []).append(c)
    # ключ предпочтения: некозырь, без очков, младше по старшинству
    def rank_key(rank: str):
        cards = by_rank[rank]
        trump_frac = sum(_is_trump(game, c) for c in cards) / len(cards)
        points = max(card_points(c) for c in cards)
        return (trump_frac, points, rank_strength(rank))

    rank = min(by_rank, key=rank_key)
    # раскладываем некозырьные копии вперёд
    cards = sorted(by_rank[rank], key=lambda c: _is_trump(game, c))
    cards = cards[: max(1, game.limit)]
    if not cards:
        return None
    return {"type": "attack", "cards": [c["id"] for c in cards]}


def _choose_defend(game: DurakGame, p: int):
    from .cards import beats as card_beats

    hand = game.hands[p]
    uncovered = game.uncovered()
    # если хоть одну карту атаки побить нечем — забираем
    for a in uncovered:
        if not any(card_beats(a, c, game.trump) for c in hand):
            return {"type": "take"}
    # выбираем самое дешёвое покрытие среди всех открытых карт атаки
    best = None  # (key, attack_id, card_id)
    for a in uncovered:
        for c in hand:
            if card_beats(a, c, game.trump):
                key = (_is_trump(game, c), card_points(c), rank_strength(c["rank"]))
                if best is None or key < best[0]:
                    best = (key, a["id"], c["id"])
    if best is None:
        return {"type": "take"}
    return {"type": "defend", "attack": best[1], "card": best[2]}


def _choose_throw(game: DurakGame, p: int):
    max_add = game.limit - len(game.table)
    if max_add <= 0:
        return {"type": "pass"}
    allowed = game.table_ranks()
    # только «пустые» некозырьные карты тех достоинств, что уже на столе
    candidates = [
        c for c in game.hands[p]
        if c["rank"] in allowed and card_points(c) == 0 and _is_trump(game, c) == 0
    ]
    if not candidates:
        return {"type": "pass"}
    rank = min({c["rank"] for c in candidates}, key=rank_strength)
    # по одной карте за раз: после каждой отбитой право подкидывания
    # возвращается заходившему, а бот успеет добавить ещё, когда дойдёт круг
    cards = [c for c in candidates if c["rank"] == rank][:1]
    return {"type": "throw", "cards": [c["id"] for c in cards]}
