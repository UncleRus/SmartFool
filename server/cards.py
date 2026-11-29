"""Карты, колода и базовые правила сопоставления для «Умного дурака».

Старшинство (от младшей к старшей): 2 3 4 5 6 7 8 9 В(джек) Д(дама) К(король)
10 Т(туз).  Десятка бьёт короля, но проигрывает тузу.
Номиналы очков за карту (одна колода — ровно 120 очков):
    2..9 -> 0, В -> 2, Д -> 3, К -> 4, 10 -> 10, Т -> 11.
Козырь бьёт некозырь; два козыря сравниваются по тому же старшинству.
Одинаковые карты из разных колод друг друга не бьют (равный номинал не
бьёт равный).
"""
from __future__ import annotations

import random

SUITS = ["s", "h", "c", "d"]
SUIT_SYMBOL = {"s": "\u2660", "h": "\u2665", "c": "\u2663", "d": "\u2666"}
SUIT_NAME_RU = {"s": "пики", "h": "черви", "c": "трефы", "d": "бубны"}
SUIT_ORDER = {"s": 0, "h": 1, "c": 2, "d": 3}

# старшинство от младшей к старшей: 10 идёт после короля, перед тузом
RANK_ORDER = ["2", "3", "4", "5", "6", "7", "8", "9", "J", "Q", "K", "10", "A"]
RANK_LABEL = {
    "J": "В", "Q": "Д", "K": "К", "A": "Т", "10": "10",
}
POINTS = {
    "2": 0, "3": 0, "4": 0, "5": 0, "6": 0, "7": 0, "8": 0, "9": 0,
    "J": 2, "Q": 3, "K": 4, "10": 10, "A": 11,
}
RANKS_36 = ["6", "7", "8", "9", "10", "J", "Q", "K", "A"]
RANKS_52 = list(RANK_ORDER)


def rank_label(rank: str) -> str:
    return RANK_LABEL.get(rank, rank)


def rank_strength(rank: str) -> int:
    """Индекс старшинства: больше — старше."""
    return RANK_ORDER.index(rank)


def card_points(card: dict) -> int:
    return POINTS[card["rank"]]


def build_deck(deck_size: int, num_decks: int) -> list[dict]:
    """Собрать колоду. deck_size — 36 или 52; num_decks — число колод."""
    ranks = RANKS_36 if deck_size == 36 else RANKS_52
    cards: list[dict] = []
    uid = 0
    for d in range(num_decks):
        for suit in SUITS:
            for rank in ranks:
                cards.append({"suit": suit, "rank": rank, "id": f"{d}-{suit}{rank}"})
                uid += 1
    return cards


def beats(attack: dict, defense: dict, trump: str) -> bool:
    """Бьёт ли карта defense карту attack при козыре trump."""
    if attack["rank"] == defense["rank"] and attack["suit"] == defense["suit"]:
        # одинаковые карты (та же масть и достоинство, в т.ч. из разных колод)
        # не бьют друг друга
        return False
    if defense["suit"] == trump:
        if attack["suit"] == trump:
            return rank_strength(defense["rank"]) > rank_strength(attack["rank"])
        return True
    if attack["suit"] == trump:
        return False
    return (
        defense["suit"] == attack["suit"]
        and rank_strength(defense["rank"]) > rank_strength(attack["rank"])
    )


def card_to_public(card: dict) -> dict:
    return {"suit": card["suit"], "rank": card["rank"], "id": card["id"]}
