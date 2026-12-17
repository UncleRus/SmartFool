"""Автопрогон партий бот-против-бота для проверки движка.

Проверяет инварианты правил:
* партия всегда завершается (нет зависаний);
* контрольная сумма каждого кона равна 120 x число колод;
* сумма очков очков всех игроков после партии даёт нулевую сумму балансов
  и нулевую сумму денежных расчётов.
"""
from __future__ import annotations

import os
import sys

# запускаем из корня проекта и без PYTHONPATH
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from server.cards import beats, rank_strength
from server.engine import DurakGame, GameError, DECK_TOTAL_POINTS, PHASE_ATTACK, PHASE_THROW
from server.ai import bot_choose


def _card(sid: str) -> dict:
    """Карта по сокращению вида '10d' — достоинство + масть."""
    return {"suit": sid[-1], "rank": sid[:-1], "id": f"0-{sid[-1]}{sid[:-1]}"}


# пары «заход / отбой» для проверки правил сопоставления (козырь — бубны)
BEAT_CASES = [
    ("10s", "10d", True),   # некозырный заход бьётся любым козырем, даже равной десяткой
    ("10s", "Jd", True),
    ("10s", "Ad", True),
    ("10s", "10s", False),  # одинаковые карты из разных колод не бьют друг друга
    ("10d", "10d", False),
    ("10s", "As", True),
    ("10s", "Js", False),   # валет младше десятки
    ("10s", "Ks", False),   # король младше десятки
    ("Ks", "10s", True),    # десятка бьёт короля
    ("As", "10s", False),
    ("Jd", "10d", True),
    ("10d", "Jd", False),
    ("6s", "6h", False),    # другая масть и не козырь — не бьёт
    ("10d", "10s", False),  # козырь некозырем не отбить
]


def check_beats() -> int:
    for atk, dfn, expected in BEAT_CASES:
        got = beats(_card(atk), _card(dfn), "d")
        if got != expected:
            raise AssertionError(f"beats({atk}, {dfn}) = {got}, ожидали {expected}")
    return len(BEAT_CASES)


def check_throw_priority() -> None:
    """Право подкидывать переходит к другому игроку только по «пасу».

    Жалоба игроков: человек заходит одной картой, защитник её бьёт — и карты
    подкидывает уже следующий по кругу бот, хотя человек «пас» не говорил.
    По правилам (V) подкидывание идёт по кругу и первым подкидывает сделавший
    заход; ход переходит дальше только тогда, когда игрок сказал «пас».
    """
    from server.cards import build_deck
    from server.engine import PHASE_ATTACK, PHASE_DEFEND, PHASE_THROW

    deck = build_deck(36, 1)
    by = {(c["suit"], c["rank"]): c for c in deck}
    find = lambda s, r: dict(by[(s, r)])

    g = DurakGame(
        [{"id": "0", "name": "Человек", "is_bot": False},
         {"id": "1", "name": "Защитник", "is_bot": True},
         {"id": "2", "name": "Бот 2", "is_bot": True}],
        deck_size=36, num_decks=1, num_rounds=1, multiplier=2, price=1.0, seed=11,
        throw_mode="circle")
    g.trump = "c"
    g.trump_card = find("c", "7")
    g.attacker, g.defender = 0, 1
    g.phase = PHASE_ATTACK
    g.table = []
    g.hands = [
        [find("s", "6"), find("h", "6"), find("c", "6"), find("c", "8")],
        [find("s", "7"), find("h", "8"), find("d", "8"), find("c", "9")],
        [find("d", "6"), find("s", "8")],
    ]
    g.in_kon = [True, True, True]
    g.bity = [[], [], []]
    g.scores = [0, 0, 0]
    g.limit = len(g.hands[1])
    g.throws_started = False
    g.throw_order = []
    g.throw_pos = 0
    g.pass_count = 0

    first_atk = g.hands[0][0]["id"]
    first_dfn = g.hands[1][0]["id"]
    second_atk = g.hands[0][1]["id"]
    second_dfn = g.hands[1][1]["id"]
    third_atk = g.hands[2][0]["id"]
    third_dfn = g.hands[1][2]["id"]

    # человек заходит, защитник бьёт: право подкидывать остаётся у человека
    g.apply(0, {"type": "attack", "cards": [first_atk]})
    g.apply(1, {"type": "defend", "attack": first_atk, "card": first_dfn})
    assert g.phase == PHASE_THROW and g.current == 0, (
        f"после отбоя подкидывает не заходивший: phase={g.phase} current={g.current}")

    # и после второй отбитой карты — тоже у человека
    g.apply(0, {"type": "throw", "cards": [second_atk]})
    g.apply(1, {"type": "defend", "attack": second_atk, "card": second_dfn})
    assert g.phase == PHASE_THROW and g.current == 0, (
        f"после второй отбитой подкидывает не заходивший: current={g.current}")

    # человек сказал «пас» — только теперь ход переходит следующему по кругу
    g.apply(0, {"type": "pass"})
    assert g.current == 2, "после паса ход не перешёл к следующему"

    # бот подкинул, защитник отбил: право подкидывать остаётся у этого бота,
    # пока он сам не скажет «пас»
    g.apply(2, {"type": "throw", "cards": [third_atk]})
    assert g.phase == PHASE_DEFEND and g.current == 1, "подкинутая карта не ушла защитнику"
    g.apply(1, {"type": "defend", "attack": third_atk, "card": third_dfn})
    assert g.current == 2, "у подкинувшего отобрали право подкидывать без «паса»"

    # сервер обязан сообщать, кто выложил карту атаки: от этого зависит, из
    # чьего места карта полетит в интерфейсе (жалоба m03976 — подкинутую ботом
    # карту показывало как ход главного игрока)
    slots = g.view(0)["table"]
    assert [s["by"] for s in slots] == [0, 0, 2], (
        f"автор карт атаки передан неверно: {[s['by'] for s in slots]}")

    g.apply(2, {"type": "pass"})
    assert g.current == 0, "после паса бота круг не вернулся к заходившему"



def check_first_move():
    """Первый ход первого кона: младший козырь показан всем, ход — после паузы."""
    for seed in range(40):
        g = DurakGame(
            [{"id": "a", "name": "Человек", "is_bot": False},
             {"id": "b", "name": "Бот 1", "is_bot": True},
             {"id": "c", "name": "Бот 2", "is_bot": True}],
            seed=seed,
        )
        assert g.phase == "first", g.phase
        v = g.view(0)
        fm = v["first_move"]
        assert fm is not None
        assert fm["player"] == g.attacker
        assert fm["card"]["suit"] == g.trump
        # это действительно младший козырь из всех козырей на руках
        hands = g.hands
        trumps = [(rank_strength(c["rank"]), p) for p in range(g.n) for c in hands[p]
                  if c["suit"] == g.trump]
        best = min(t for t, _ in trumps)
        assert rank_strength(fm["card"]["rank"]) == best
        assert fm["player"] in {p for t, p in trumps if t == best}
        # без подтверждения ходить нельзя
        try:
            g.apply(0, {"type": "attack", "cards": [g.hands[0][0]["id"]]})
        except GameError:
            pass
        else:
            raise AssertionError("ход до подтверждения прошёл")
        assert v["first_left"] > 0
        assert "ready" not in g.legal(0)
        # ход начинается сам по таймеру, без подтверждений
        g.start_first_turn()
        assert g.phase == "attack", g.phase
        assert g.view(0)["first_move"] is None
    print("первый ход: младший козырь показан, ход после паузы: ok")

    # после кона с ничьей правило то же: младший козырь, тот же сдатчик
    for seed in range(20):
        g = DurakGame(
            [{"id": "a", "name": "Человек", "is_bot": False},
             {"id": "b", "name": "Бот 1", "is_bot": True},
             {"id": "c", "name": "Бот 2", "is_bot": True}],
            num_rounds=5, seed=seed,
        )
        g.start_first_turn()
        dealer_before = g.dealer
        g._finish_round(None)               # ничья: Дурака нет
        g.start_pending_round()             # начинается следующий кон
        assert g.dealer == dealer_before, (g.dealer, dealer_before)
        assert g.phase == "first", g.phase
        fm = g.view(0)["first_move"]
        assert fm is not None and fm["card"]["suit"] == g.trump
        trumps = [(rank_strength(c["rank"]), p) for p in range(g.n) for c in g.hands[p]
                  if c["suit"] == g.trump]
        best = min(t for t, _ in trumps)
        assert rank_strength(fm["card"]["rank"]) == best
    # а после кона с Дураком показа младшего козыря быть не должно
    for seed in range(20):
        g = DurakGame(
            [{"id": "a", "name": "Человек", "is_bot": False},
             {"id": "b", "name": "Бот 1", "is_bot": True},
             {"id": "c", "name": "Бот 2", "is_bot": True}],
            num_rounds=5, seed=seed,
        )
        g.start_first_turn()
        durak = (g.attacker + 1) % g.n
        g._finish_round(durak)             # обычный кон: Дурак есть
        g.start_pending_round()
        assert g.phase == "attack", g.phase
        assert g.view(0)["first_move"] is None
        assert g.attacker == (durak + 1) % g.n  # слева от Дурака
    print("после кона с Дураком: без показа козыря: ok")
    print("после ничьей: младший козырь и прежний сдатчик: ok")


def check_mixed_throw() -> None:
    """Регрессия m03723: подкидывать можно карты разных достоинств.

    На столе валет и семёрка бубей, в руке семёрка и валет пик — обе карты
    подкидываются одним ходом: правило «одно достоинство» относится только
    к заходу (V.5 кодекса).
    """
    from server.cards import build_deck
    from server.engine import PHASE_ATTACK, PHASE_DEFEND, PHASE_THROW

    deck = build_deck(36, 1)
    by = {(c["suit"], c["rank"]): c for c in deck}
    find = lambda s, r: dict(by[(s, r)])

    g = DurakGame(
        [{"id": "0", "name": "Человек", "is_bot": False},
         {"id": "1", "name": "Защитник", "is_bot": True},
         {"id": "2", "name": "Бот 2", "is_bot": True}],
        deck_size=36, num_decks=1, num_rounds=1, multiplier=2, price=1.0, seed=12)
    g.trump = "c"
    g.trump_card = find("c", "7")
    g.attacker, g.defender = 0, 1
    g.phase = PHASE_ATTACK
    g.hands = [
        [find("d", "7"), find("s", "7"), find("s", "J"), find("h", "9")],
        [find("d", "J"), find("c", "9"), find("c", "10"), find("d", "6")],
        [find("c", "6"), find("c", "8")],
    ]
    g.in_kon = [True, True, True]
    g.bity = [[], [], []]
    g.scores = [0, 0, 0]
    g.limit = len(g.hands[1])
    g.throws_started = False
    g.throw_order = []
    g.throw_pos = 0
    g.pass_count = 0

    d7, s7, sj, h9 = (c["id"] for c in g.hands[0])
    dj, c9, c10 = g.hands[1][0]["id"], g.hands[1][1]["id"], g.hands[1][2]["id"]

    # заход семёркой бубей, защитник кроет валетом бубей — на столе 7 и J
    g.apply(0, {"type": "attack", "cards": [d7]})
    g.apply(1, {"type": "defend", "attack": d7, "card": dj})
    assert g.phase == PHASE_THROW and g.current == 0, "право подкидывать потеряно"
    assert "J" in g.table_ranks() and "7" in g.table_ranks(), g.table_ranks()

    # ключевой случай жалобы: на столе J♦ и 7♦, в руке 7♠ и J♠ — обе сразу
    ranks = g.legal(0)["throw"]["ranks"]
    assert s7 in ranks.get("7", []) and sj in ranks.get("J", []), ranks
    g.apply(0, {"type": "throw", "cards": [s7, sj]})
    assert g.phase == PHASE_DEFEND and g.current == 1, "подкинутые карты не ушли защитнику"
    assert len(g.table) == 3, len(g.table)
    g.apply(1, {"type": "defend", "attack": s7, "card": c9})
    g.apply(1, {"type": "defend", "attack": sj, "card": c10})
    assert [c["id"] for c in g.hands[0]] == [h9], "обе подкинутые карты должны уйти из руки"

    # карта, достоинства которой на столе нет, по-прежнему запрещена
    g2 = DurakGame(
        [{"id": "0", "name": "Человек", "is_bot": False},
         {"id": "1", "name": "Защитник", "is_bot": True}],
        deck_size=36, num_decks=1, num_rounds=1, multiplier=2, price=1.0, seed=13)
    g2.trump = "c"
    g2.trump_card = find("c", "7")
    g2.attacker, g2.defender = 0, 1
    g2.phase = PHASE_ATTACK
    g2.hands = [[find("d", "J"), find("h", "9")], [find("d", "Q"), find("d", "9")]]
    g2.in_kon = [True, True]
    g2.bity = [[], []]
    g2.scores = [0, 0]
    g2.limit = 2
    g2.throws_started = False
    g2.throw_order = []
    g2.throw_pos = 0
    g2.pass_count = 0
    jd2, h9, dq2 = g2.hands[0][0]["id"], g2.hands[0][1]["id"], g2.hands[1][0]["id"]
    g2.apply(0, {"type": "attack", "cards": [jd2]})
    g2.apply(1, {"type": "defend", "attack": jd2, "card": dq2})
    try:
        g2.apply(0, {"type": "throw", "cards": [h9]})
    except GameError:
        pass
    else:
        raise AssertionError("подкинули девятку, которой нет на столе")


def check_break() -> None:
    """Между конами — пауза: новый кон только после подтверждения (или таймаута)."""
    from server.cards import build_deck
    from server.engine import PHASE_ATTACK, PHASE_BREAK

    deck = build_deck(36, 1)
    by = {(c["suit"], c["rank"]): c for c in deck}
    find = lambda s, r: dict(by[(s, r)])

    g = DurakGame(
        [{"id": "0", "name": "Человек", "is_bot": False},
         {"id": "1", "name": "Бот", "is_bot": True}],
        deck_size=36, num_decks=1, num_rounds=3, multiplier=2, price=1.0,
        seed=21, break_seconds=5.0)
    g.trump = find("c", "7")
    g.attacker, g.defender = 0, 1
    g.phase = PHASE_ATTACK
    rounds_before = g.round_no
    g._finish_round(durak=0)
    assert g.phase == PHASE_BREAK, f"после кона нет паузы: {g.phase}"
    assert g.ready == {1}, f"бот должен подтверждать сразу: {g.ready}"
    assert g.round_no == rounds_before + 1, "номер кона не сдвинулся"
    assert 0 < g.break_left() <= 5.0, g.break_left()
    assert g.view(0)["phase"] == PHASE_BREAK
    assert g.view(0)["round_no"] == rounds_before, "в паузе показывается уже следующий кон"
    assert g.legal(0)["ready"]["can_ready"] is True
    assert g.legal(0)["ready"]["waiting"] == ["Человек"]
    try:
        g.apply(0, {"type": "attack", "cards": []})
    except GameError:
        pass
    else:
        raise AssertionError("в паузе приняли ход")
    g.apply(0, {"type": "ready"})
    assert g.phase != PHASE_BREAK, "после подтверждения кон не начался"
    assert g.ready == set(), "готовность не сброшена"

    # вышло время паузы — кон начинается сам
    g._finish_round(durak=None)
    assert g.phase == PHASE_BREAK
    g.break_started -= 6.0
    assert g.break_left() == 0.0
    g.start_pending_round()
    assert g.phase != PHASE_BREAK, "по таймауту кон не начался"



def check_took_mark() -> None:
    """Метка «взял карты»: серый абрис живёт ровно следующий ход (m07499, m07569)."""
    from server.cards import build_deck
    from server.engine import PHASE_ATTACK

    deck = build_deck(36, 1)
    find = lambda su, r: dict(next(c for c in deck if c["suit"] == su and c["rank"] == r))

    g = DurakGame(
        [{"id": "0", "name": "Человек", "is_bot": False},
         {"id": "1", "name": "Защитник", "is_bot": True},
         {"id": "2", "name": "Третий", "is_bot": True}],
        deck_size=36, num_decks=1, num_rounds=6, multiplier=2, price=1.0, seed=77)
    g.trump = "d"
    g.trump_card = find("d", "7")
    g.attacker, g.defender = 0, 1
    g.phase = PHASE_ATTACK
    g.table = []
    g.limit = len(g.hands[1])
    g.hands[0] = [find("c", "9"), find("c", "8"), find("c", "6")]
    g.hands[1] = [find("s", "K"), find("h", "K")]
    g.apply(0, {"type": "attack", "cards": [g.hands[0][0]["id"]]})
    assert g.current == 1
    g.apply(1, {"type": "take"})
    v = g.view(0)
    assert v["took"] == 1, f"метка о заборе не выставлена: {v['took']}"
    assert v["thrower"] is None, "в атаке некому подкидывать"
    # в следующем ходу защитник может быть заходящим — тогда он снова атакующий
    took = v["took"]
    start_attacker = v["attacker"]
    # проигрываем ходы, пока не начнётся следующий (сменится заходящий)
    guard = 0
    while guard < 80 and g.view(0)["attacker"] == start_attacker:
        guard += 1
        v = g.view(0)
        p = v["current"]
        if p is None:
            break
        if v["phase"] == "attack":
            ranks = g.legal(p)["attack"]["ranks"]
            cid = next(iter(ranks.values()))[0]
            g.apply(p, {"type": "attack", "cards": [cid]})
        elif v["phase"] == "defend":
            opts = [o for o in g.legal(p)["defend"]["options"] if o["cards"]]
            if opts:
                g.apply(p, {"type": "defend", "attack": opts[0]["attack"], "card": opts[0]["cards"][0]})
            else:
                g.apply(p, {"type": "take"})
        elif v["phase"] == "throw":
            g.apply(p, {"type": "pass"})
        else:
            break
    assert g.view(0)["took"] != took, "метка «взял карты» не снимается"


def play_game(n, deck_size, num_decks, num_rounds, multiplier, seed, throw_mode="circle",
              level="normal"):
    players = [{"id": f"p{i}", "name": f"Игрок{i+1}", "is_bot": True} for i in range(n)]
    game = DurakGame(
        players,
        deck_size=deck_size,
        num_decks=num_decks,
        num_rounds=num_rounds,
        multiplier=multiplier,
        price=1.0,
        seed=seed,
        throw_mode=throw_mode,
    )
    steps = 0
    while not game.finished:
        steps += 1
        if steps > 200000:
            raise AssertionError(f"возможен цикл: seed={seed} n={n} steps={steps}")
        if game.phase == "first":
            game.start_first_turn()   # в тестах паузу показа не ждём
            continue
        if game.phase == "linger":
            game.finish_linger()      # паузу на последние карты кона тоже не ждём
            continue
        p = game.current
        if p is None:
            raise AssertionError("нет текущего игрока, но игра не завершена")
        action = bot_choose(game, p, level)
        if action is None:
            raise AssertionError(f"бот не нашёл хода: phase={game.phase} p={p}")
        game.apply(p, action)
    # инварианты
    expected = DECK_TOTAL_POINTS * num_decks
    for rr in game.round_results:
        assert rr["control"] == expected, f"контроль {rr['control']} != {expected}"
    assert abs(sum(game.balances)) < 1e-6, f"сумма балансов {sum(game.balances)}"
    assert abs(sum(game.money)) < 1e-6, f"сумма денег {sum(game.money)}"
    return game, steps


def check_linger() -> None:
    """Последние карты кона висят на столе, итоги показываются после паузы."""
    g = DurakGame(
        [{"id": "a", "name": "Человек", "is_bot": False},
         {"id": "b", "name": "Бот 1", "is_bot": True}],
        num_rounds=2, seed=7,
    )
    g.start_first_turn()
    # добиваемся последнего хода кона: у защищающегося одна карта, колода пуста
    g.deck = []
    g.hands = [[{"suit": "s", "rank": "6", "id": "0-s6"}],
               [{"suit": "s", "rank": "7", "id": "0-s7"}]]
    g.in_kon = [True, True]
    g.attacker = 0
    g.defender = 1
    g.start_attack = 0
    g.table = []
    g.phase = "attack"
    g.limit = 1
    g.apply(0, {"type": "attack", "cards": ["0-s6"]})
    g.apply(1, {"type": "defend", "attack": "0-s6", "card": "0-s7"})
    g.apply(1, {"type": "pass"}) if g.phase == "throw" else None
    # ход закончился отбоем: кон закончен, но карты ещё на столе
    assert g.phase == "linger", g.phase
    v = g.view(0)
    assert len(v["table"]) == 1 and v["table"][0]["defense"] is not None, v["table"]
    assert v["linger_left"] > 0
    try:
        g.apply(0, {"type": "attack", "cards": []})
    except GameError:
        pass
    else:
        raise AssertionError("действие в паузе принято")
    g.finish_linger()
    assert g.phase in ("break", "over"), g.phase
    assert g.round_results, "итоги кона не записаны"
    print("пауза перед итогами кона: последняя пара на столе: ok")


def check_durak_hand() -> None:
    """Итоги кона несут карты Дурака: за них начислен штраф, их видно в окне итогов."""
    from server.cards import build_deck, card_points
    from server.engine import PHASE_BREAK

    deck = build_deck(36, 1)
    by = {(c["suit"], c["rank"]): c for c in deck}
    find = lambda s, r: dict(by[(s, r)])

    g = DurakGame(
        [{"id": "0", "name": "Человек", "is_bot": False},
         {"id": "1", "name": "Бот", "is_bot": True}],
        deck_size=36, num_decks=1, num_rounds=3, multiplier=3, price=1.0,
        seed=33, break_seconds=60.0)
    g.trump = find("c", "7")
    g.hands = [[find("c", "6"), find("d", "K")], [find("h", "10"), find("s", "A"), find("s", "9")]]
    g.bity = [[find("s", "Q")], [find("h", "8")]]
    g._finish_round(durak=1)
    rec = g.round_results[-1]
    assert [c["id"] for c in rec["durak_hand"]] == [c["id"] for c in g.hands[1]], rec["durak_hand"]
    hand_pts = sum(card_points(c) for c in g.hands[1])       # 10 + 11 + 0 = 21
    assert rec["durak_hand_points"] == hand_pts == 21, rec["durak_hand_points"]
    assert rec["delta"] == [3, -hand_pts * 3], rec["delta"]   # бита бота — пустая восьмёрка
    assert g.phase == PHASE_BREAK
    # у кона без Дурака карт нет
    g2 = DurakGame(
        [{"id": "0", "name": "Человек", "is_bot": False},
         {"id": "1", "name": "Бот", "is_bot": True}],
        deck_size=36, num_decks=1, num_rounds=3, multiplier=2, price=1.0, seed=34)
    g2.trump = find("c", "7")
    g2.hands = [[], []]
    g2.bity = [[find("s", "Q")], []]
    g2._finish_round(durak=None)
    assert g2.round_results[-1]["durak_hand"] == []
    assert g2.round_results[-1]["durak_hand_points"] == 0


def check_seat_limit() -> None:
    """За столом — не больше восьми игроков, и движок это тоже проверяет."""
    def players(n: int) -> list[dict]:
        return [{"id": i, "name": f"P{i}", "is_bot": True} for i in range(n)]

    game = DurakGame(players(8), deck_size=52, num_rounds=2, seed=1)
    assert len(game.players) == 8
    for n in (1, 9, 10):
        try:
            DurakGame(players(n), deck_size=52, num_rounds=2, seed=1)
        except GameError:
            continue
        raise AssertionError(f"движок принял {n} игроков")


def check_draw_report() -> None:
    """Сервер сообщает, кому и сколько карт пришло из колоды — по этому клиент рисует добор."""
    g = DurakGame(
        [{"id": "a", "name": "Человек", "is_bot": False},
         {"id": "b", "name": "Бот 1", "is_bot": True}],
        num_rounds=2, seed=11,
    )
    g.start_first_turn()
    v = g.view(0)
    assert v["draws"] == [] and v["draw_seq"] == 0, v["draws"]
    # заход одной картой: после хода все добирают до шести
    card = g.hands[0][0]
    g.apply(0, {"type": "attack", "cards": [card["id"]]})
    if g.phase == "throw":
        g.apply(0, {"type": "pass"})
    if g.phase == "defend":
        g.apply(1, {"type": "take"})
    v = g.view(0)
    assert v["draw_seq"] == 1, v["draw_seq"]
    got = {d["player"]: d["count"] for d in v["draws"]}
    # заходивший сыграл одну карту — он и добрал одну; защищавшийся не терял карт
    assert got.get(0) == 1, got
    # забравший карты бот добрал до шести сам, заходивший сыграл одну и добрал одну
    assert v["players"][0]["hand_count"] == 6, v["players"]
    # повторное состояние без добора не двигает счётчик
    seq = v["draw_seq"]
    assert g.view(1)["draw_seq"] == seq


def check_defaults() -> None:
    """Настройки партии по умолчанию: приоритет заходящего и цена очка 10."""
    from server.rooms import DEFAULT_SETTINGS
    assert DEFAULT_SETTINGS["throw_mode"] == "priority", DEFAULT_SETTINGS
    assert DEFAULT_SETTINGS["price"] == 10.0, DEFAULT_SETTINGS
    g = DurakGame([{"id": "a", "name": "A"}, {"id": "b", "name": "B"}], seed=1)
    assert g.throw_mode == "priority", g.throw_mode
    assert g.price == 10.0, g.price


def check_throw_modes() -> None:
    """Режим подкидывания: по кругу или с приоритетом заходящего."""
    def setup(mode: str):
        g = DurakGame(
            [{"id": f"p{i}", "name": f"Игрок {i}"} for i in range(4)],
            num_rounds=2, seed=7, throw_mode=mode,
        )
        g.start_first_turn()
        atk, dfn = g.attacker, g.defender
        rest = [q for q in g._cw(atk) if q != dfn]
        nxt = rest[1]
        def hand(p, cards):
            g.hands[p] = [{"suit": s, "rank": r, "id": i} for (s, r, i) in cards]
        hand(atk, [("s", "6", "A6"), ("s", "9", "A9"), ("h", "2", "A2")])
        hand(dfn, [("s", "7", "D7"), ("s", "8", "D8"), ("h", "3", "D3")])
        hand(nxt, [("s", "7", "N7"), ("c", "4", "N4"), ("d", "5", "N5")])
        for q in range(4):
            if q not in (atk, dfn, nxt):
                hand(q, [("h", "4", f"X{q}a"), ("h", "5", f"X{q}b")])
        g.limit = len(g.hands[dfn])
        return g, atk, dfn, nxt

    def first_two(g, atk, dfn, nxt):
        g.apply(atk, {"type": "attack", "cards": ["A6"]})
        g.apply(dfn, {"type": "defend", "attack": "A6", "card": "D7"})
        assert g.phase == PHASE_THROW and g.current == atk
        g.apply(atk, {"type": "pass"})
        assert g.current == nxt, "после паса заходящего право у следующего"
        g.apply(nxt, {"type": "throw", "cards": ["N7"]})
        g.apply(dfn, {"type": "defend", "attack": "N7", "card": "D8"})

    # по кругу: право остаётся у того, кто подкинул
    g, atk, dfn, nxt = setup("circle")
    first_two(g, atk, dfn, nxt)
    assert g.phase == PHASE_THROW and g.current == nxt, "по кругу право у подкинувшего"

    # с приоритетом: после покрытой карты право снова у заходящего
    g, atk, dfn, nxt = setup("priority")
    first_two(g, atk, dfn, nxt)
    assert g.phase == PHASE_THROW and g.current == atk, "приоритет: право снова у заходящего"
    assert g.view(0)["throw_mode"] == "priority"
    # сказал пас — на этом шаге больше не подкидывает
    g.apply(atk, {"type": "pass"})
    assert g.current == nxt

    try:
        DurakGame([{"id": "a", "name": "A"}, {"id": "b", "name": "B"}], throw_mode="weird")
        raise AssertionError("неизвестный режим подкидывания принят")
    except GameError:
        pass

    # «по кругу»: после пасов очередь снова доходит до заходящего и он подкидывает
    g = DurakGame(
        [{"id": "a", "name": "A"}, {"id": "b", "name": "B"}, {"id": "c", "name": "C"}],
        num_rounds=2, seed=5, throw_mode="circle",
    )
    g.start_first_turn()
    atk, dfn = g.attacker, g.defender
    third = [q for q in g._cw(atk) if q not in (atk, dfn)][0]
    def put(p, cards):
        g.hands[p] = [{"suit": s, "rank": r, "id": i} for (s, r, i) in cards]
    # у заходящего должен остаться запас карт: вышедший из кона подкидывать
    # уже не может, и ход закончился бы раньше описанного круга
    put(atk, [("s", "6", "A6"), ("h", "6", "A6h"), ("d", "7", "A7d"), ("h", "7", "A7h")])
    put(dfn, [("s", "7", "B7s"), ("h", "8", "B8h"), ("c", "8", "B8c"), ("d", "8", "B8d"),
              ("d", "9", "B9d")])
    put(third, [("c", "7", "C7c"), ("h", "4", "C4"), ("d", "5", "C5")])
    g.in_kon = [True, True, True]
    g.limit = len(g.hands[dfn])
    g.apply(atk, {"type": "attack", "cards": ["A6"]})
    g.apply(dfn, {"type": "defend", "attack": "A6", "card": "B7s"})
    g.apply(atk, {"type": "pass"})
    assert g.current == third, "после паса заходящего очередь у следующего"
    g.apply(third, {"type": "throw", "cards": ["C7c"]})
    g.apply(dfn, {"type": "defend", "attack": "C7c", "card": "B8c"})
    g.apply(third, {"type": "pass"})
    assert g.phase == PHASE_THROW and g.current == atk, "по кругу право вернулось заходящему"
    g.apply(atk, {"type": "throw", "cards": ["A7d"]})
    g.apply(dfn, {"type": "defend", "attack": "A7d", "card": "B8d"})
    g.apply(atk, {"type": "pass"})
    # заходящий сказал «пас» — очередь переходит к третьему, а не конец хода
    assert g.phase == PHASE_THROW and g.current == third, "после паса заходящего очередь у третьего"
    g.apply(third, {"type": "pass"})
    assert g.phase != PHASE_THROW, "после круга пасов ход заканчивается"
    assert len(g.bity[dfn]) == 6, "все шесть карт стола ушли в отбой"


def check_hard_throw_no_points() -> None:
    """«Хитрец» рассматривает подкидывание любых допустимых карт.

    Ограничение на подкидывание очков и козырей в дебюте отменено: «Хитрец»
    оценивает каждый вариант разыгрыванием кона (и с колодой, и в эндшпиле).
    """
    from server.ai import DEBUT_FRACTION, _hard_candidates

    def setup(deck_left: int, hand: list[dict], table_ranks: list[str]):
        g = DurakGame(
            [{"id": f"p{i}", "name": f"Игрок {i}"} for i in range(3)],
            num_rounds=2, seed=5, throw_mode="priority",
        )
        g.start_first_turn()
        g.trump = "d"
        g.deck = [{"suit": "h", "rank": "6", "id": f"X{i}"} for i in range(deck_left)]
        g.hands[g.attacker] = []
        g.hands[g.defender] = [{"suit": "h", "rank": "9", "id": "H9"}]
        g.hands[2] = list(hand)
        g.table = [{"attack": {"suit": "c", "rank": r, "id": "T" + r}, "defense": None}
                   for r in table_ranks]
        g.limit = 6
        g.phase = PHASE_THROW
        g.throw_mode = "priority"
        g.throw_order = [2]
        g.throw_pos = 0
        g.passed = set()
        return g

    hand = [{"suit": "c", "rank": "10", "id": "H10"},
            {"suit": "c", "rank": "A", "id": "HA"},
            {"suit": "d", "rank": "7", "id": "H7"},
            {"suit": "h", "rank": "6", "id": "H6"}]
    all_cards = ["10", "A", "7", "6"]

    # «Хитрец» оценивает каждый вариант разыгрыванием кона: доступны все
    # допустимые карты — и с колодой (дебют), и в эндшпиле; пас остаётся
    for deck_left in (24, 5, 0):
        g = setup(deck_left, hand, all_cards)
        cands = _hard_candidates(g, 2)
        thrown = {cid for c in cands if c["type"] == "throw" for cid in c["cards"]}
        assert {"H10", "HA", "H7", "H6"} <= thrown, \
            f"колода={deck_left}: доступны все допустимые карты: {cands}"
        assert any(c["type"] == "pass" for c in cands), "пас должен оставаться"
        singles = [c for c in cands if c["type"] == "throw" and len(c["cards"]) == 1]
        groups = [c for c in cands if c["type"] == "throw" and len(c["cards"]) > 1]
        assert singles and groups, f"нужны и одиночные, и групповые варианты: {cands}"


def check_hard_attack_debut() -> None:
    """«Хитрец» в дебюте заходит только «безопасными» достоинствами.

    Если на руке есть некозыри без очков, кандидаты захода строятся только по
    ним; когда колода опустела — снова доступны все карты.
    """
    from server.ai import DEBUT_FRACTION, _hard_candidates

    def setup(deck_left: int, hand: list[dict]):
        g = DurakGame(
            [{"id": f"p{i}", "name": f"Игрок {i}"} for i in range(3)],
            num_rounds=2, seed=5,
        )
        g.start_first_turn()
        g.trump = "d"
        g.deck = [{"suit": "h", "rank": "6", "id": f"X{i}"} for i in range(deck_left)]
        g.hands[g.attacker] = list(hand)
        g.hands[g.defender] = [{"suit": "h", "rank": "9", "id": "H9"}]
        g.hands[2] = [{"suit": "h", "rank": "8", "id": "H8"}]
        g.phase = PHASE_ATTACK
        return g

    hand = [{"suit": "s", "rank": "10", "id": "H10"},
            {"suit": "h", "rank": "A", "id": "HA"},
            {"suit": "d", "rank": "7", "id": "H7"},
            {"suit": "c", "rank": "6", "id": "H6"},
            {"suit": "h", "rank": "6", "id": "H6h"}]

    g = setup(24, hand)
    g.attacker = 0
    cands = _hard_candidates(g, 0)
    ranks = {next(c["rank"] for c in hand if c["id"] == act["cards"][0]) for act in cands}
    assert ranks == {"6"}, f"в дебюте заход только безопасным достоинством: {ranks}"

    # только дорогие карты — кандидаты не пусты (заходим тем, что есть)
    g = setup(24, [c for c in hand if c["rank"] != "6"])
    g.attacker = 0
    cands = _hard_candidates(g, 0)
    assert cands, "без безопасных достоинств бот всё равно должен иметь ход"

    # эндшпиль: колода пуста — доступны все достоинства
    g = setup(0, hand)
    g.attacker = 0
    cands = _hard_candidates(g, 0)
    ranks = {next(c["rank"] for c in hand if c["id"] == act["cards"][0]) for act in cands}
    assert ranks == {"10", "A", "7", "6"}, f"в эндшпиле доступны все достоинства: {ranks}"

    # доля от общего числа карт: в колоде 52 порог 15% = 7.8 карты, 6 карт — эндшпиль,
    # а в двух колодах по 36 (72 карты) порог 10.8 — 12 карт ещё дебют
    g = setup(6, hand)
    g.deck_size, g.num_decks = 52, 1
    g.attacker = 0
    cands = _hard_candidates(g, 0)
    ranks = {next(c["rank"] for c in hand if c["id"] == act["cards"][0]) for act in cands}
    assert ranks == {"10", "A", "7", "6"}, f"52 карты, 6 в колоде — эндшпиль: {ranks}"
    g = setup(12, hand)
    g.deck_size, g.num_decks = 36, 2
    g.attacker = 0
    cands = _hard_candidates(g, 0)
    ranks = {next(c["rank"] for c in hand if c["id"] == act["cards"][0]) for act in cands}
    assert ranks == {"6"}, f"две колоды по 36, 12 в колоде — ещё дебют: {ranks}"


def check_known_cards() -> None:
    """Карточный учёт: засветка при защите, забор карт, открытый козырь."""
    g = DurakGame(
        [{"id": "a", "name": "Атакующий", "is_bot": False},
         {"id": "b", "name": "Защитник", "is_bot": False}],
        num_rounds=2, seed=5, throw_mode="priority",
    )
    g.start_first_turn()
    g.trump = "d"
    g.deck = [{"suit": "h", "rank": "6", "id": "D1"}, {"suit": "h", "rank": "7", "id": "D2"}]
    c7 = {"suit": "c", "rank": "7", "id": "C7"}
    c7b = {"suit": "c", "rank": "7", "id": "C7b"}
    s9 = {"suit": "s", "rank": "9", "id": "S9"}
    d6 = {"suit": "d", "rank": "6", "id": "D6"}
    g.hands[g.attacker] = [c7, c7b]
    g.hands[g.defender] = [d6, s9]
    g.known_hands = [{} for _ in range(g.n)]
    g.limit = 2
    # защитник бьёт 7c козырем (засветил) и берёт — все карты стола уходят
    # к нему и становятся известны
    g.apply(g.attacker, {"type": "attack", "cards": ["C7"]})
    g.apply(g.defender, {"type": "defend", "attack": "C7", "card": "D6"})
    # пока карты лежат на столе, на руке их ещё нет — учёт пуст
    assert g.known_hands[g.defender] == {}, \
        f"карты на столе ещё не на руке: {g.known_hands[g.defender]}"
    assert g.known_hands[g.attacker] == {}, "атакующий карт не засвечивал"
    # теперь защитник берёт карты: все карты стола уходят к нему и становятся известны
    g.apply(g.attacker, {"type": "throw", "cards": ["C7b"]})
    g.apply(g.defender, {"type": "take"})
    known = dict(g.known_hands[g.defender])
    assert known == {("c", "7"): 2, ("d", "6"): 1}, \
        f"защитник забрал карты стола (7c, 6d, 7c): {known}"
    # карта ушла с руки в игру — счётчик уменьшается
    g2 = DurakGame([{"id": "a", "name": "A"}, {"id": "b", "name": "B"}], num_rounds=2, seed=6)
    g2.start_first_turn()
    g2.known_hands[0] = {("c", "9"): 1}
    g2.hands[0] = [{"suit": "c", "rank": "9", "id": "C9"}]
    g2._pull(0, "C9")
    assert ("c", "9") not in g2.known_hands[0], "сыгранная карта перестаёт быть известной"
    # если известных было две одинаковых — после одной сыгранной вторая остаётся
    g2.hands[0] = [{"suit": "c", "rank": "9", "id": "C9a"}, {"suit": "c", "rank": "9", "id": "C9b"}]
    g2.known_hands[0] = {("c", "9"): 2}
    g2._pull(0, "C9a")
    assert g2.known_hands[0].get(("c", "9")) == 1, "вторая 9c всё ещё известна"


def check_sample_worlds_known() -> None:
    """Сэмплированные раздачи учитывают открытые карты на руках."""
    from server.ai import _sample_worlds, _known_hand_cards
    g = DurakGame(
        [{"id": f"p{i}", "name": f"Игрок {i}", "is_bot": True} for i in range(3)],
        num_rounds=3, seed=11, throw_mode="priority",
    )
    g.start_first_turn()
    checked = 0
    guard = 0
    while not g.finished and checked < 4 and guard < 3000:
        guard += 1
        if g.phase == "linger":
            g.finish_linger(); continue
        if g.phase == "first":
            g.start_first_turn(); continue
        if g.phase == "break":
            for i in range(g.n): g.mark_ready(i)
            continue
        # выбираем «Хитреца» так, чтобы у кого-то из ДРУГИХ были открытые карты
        for p in range(g.n):
            if g.current != p:
                continue
            known_others = [q for q in range(g.n) if q != p and _known_hand_cards(g, q)]
            if known_others and g.phase in ("attack", "defend", "throw"):
                worlds = _sample_worlds(g, p, 10)
                assert worlds, f"миры не построились (фаза {g.phase})"
                for w in worlds:
                    for q in known_others:
                        have = [(c["suit"], c["rank"]) for c in w.hands[q]]
                        for c in _known_hand_cards(g, q):
                            assert (c["suit"], c["rank"]) in have, \
                                f"известная карта {c} игрока {q} не у него в мире: {have}"
                    ids = [c["id"] for h in w.hands for c in h] + [c["id"] for c in w.deck]
                    assert len(ids) == len(set(ids)), f"дубли карт в мире: {ids}"
                    assert [len(w.hands[q]) for q in range(w.n)] == [len(g.hands[q]) for q in range(g.n)], \
                        "размеры рук должны сохраняться"
                checked += 1
                break
        # обычный ход, чтобы продвинуть партию
        from server.ai import bot_choose
        p = g.current
        act = bot_choose(g, p, "normal")
        try:
            g.apply(p, act)
        except GameError:
            from server.ai import _fallback_action
            g.apply(p, _fallback_action(g, p))
    assert checked >= 1, "не нашлось состояния с открытыми картами у других игроков"


def check_normal_throw() -> None:
    """«Обычный» подкидывает безопасные карты в дебюте и любые — в эндшпиле.

    Ошибка: бот-«Обычный» пасовал, хотя мог подкинуть, — копил руку и
    проигрывал даже «Простаку». Теперь он подкидывает допустимые карты, но
    пока колода не опустела, не отдаёт в биту очки и козыри, если есть
    «пустые» некозыри.
    """
    from server.ai import DEBUT_FRACTION, _normal_choose, _uncovered
    g = DurakGame(
        [{"id": f"p{i}", "name": f"Игрок {i}"} for i in range(3)],
        num_rounds=2, seed=5, throw_mode="priority",
    )
    g.start_first_turn()
    g.trump = "d"
    # колода 36 карт: порог дебюта 15% = 5 карт, оставляем 24 карты — дебют
    g.deck = [{"suit": "h", "rank": "6", "id": f"X{i}"} for i in range(24)]
    g.hands[g.attacker] = []
    g.hands[g.defender] = [{"suit": "h", "rank": "9", "id": "H9"}]
    g.hands[2] = [{"suit": "d", "rank": "7", "id": "DS7"},
                  {"suit": "c", "rank": "8", "id": "C8"},
                  {"suit": "c", "rank": "10", "id": "C10"},
                  {"suit": "h", "rank": "6", "id": "H6"}]
    g.table = [{"attack": {"suit": "c", "rank": "8", "id": "T8"}, "defense": None},
               {"attack": {"suit": "c", "rank": "7", "id": "T7"}, "defense": None}]
    g.limit = 6
    g.phase = PHASE_THROW
    g.throw_order = [2]
    g.throw_pos = 0
    g.passed = set()
    # дебют: козырь и десятка остаются в руке, подкидываются только пустые некозыри
    act = _normal_choose(g, 2)
    assert act["type"] == "throw", f"обычный должен подкидывать: {act}"
    assert act["cards"] == ["C8"], f"в дебюте только некозырь без очков: {act['cards']}"
    # эндшпиль: колода пуста — можно всё, сначала некозыри без очков и младшие
    g.deck = []
    act = _normal_choose(g, 2)
    assert act["type"] == "throw", f"обычный должен подкидывать: {act}"
    assert act["cards"] == ["C8", "DS7"], f"сначала некозырь без очков, затем козырь: {act['cards']}"
    # в дебюте без пустых карт — пас
    g.deck = [{"suit": "h", "rank": "6", "id": f"X{i}"} for i in range(24)]
    g.hands[2] = [{"suit": "d", "rank": "7", "id": "DS7"},
                  {"suit": "c", "rank": "10", "id": "C10"}]
    act = _normal_choose(g, 2)
    assert act["type"] == "pass", f"в дебюте без пустых карт — пас: {act}"


def check_bot_cover_first() -> None:
    """Бот не начинает крыть, если все открытые карты покрыть нельзя (m10459).

    Если на бота зашли несколькими картами и он не может покрыть все разом,
    он должен сразу забрать, а не крыть часть карт, а потом «передумать».
    Если покрыть всё можно — первое действие не «беру», а именно защита.
    """
    from server.ai import _hard_candidates

    def setup():
        g = DurakGame(
            [{"id": f"p{i}", "name": f"Игрок {i}"} for i in range(4)],
            num_rounds=2, seed=11,
        )
        g.start_first_turn()
        g.trump = "d"
        atk, dfn = g.attacker, g.defender
        g.hands[atk] = []
        g.hands[dfn] = []
        g.limit = 5
        return g, atk, dfn

    # нельзя покрыть все три: на руке только две бьющие карты (6h не бьёт)
    g, atk, dfn = setup()
    g.hands[atk] = [{"suit": "s", "rank": "7", "id": "A7"},
                    {"suit": "s", "rank": "7", "id": "A7b"},
                    {"suit": "c", "rank": "7", "id": "A7c"}]
    g.hands[dfn] = [{"suit": "s", "rank": "9", "id": "D9"},
                    {"suit": "c", "rank": "8", "id": "D8"},
                    {"suit": "h", "rank": "6", "id": "D6"}]
    g.apply(atk, {"type": "attack", "cards": ["A7", "A7b", "A7c"]})
    for lvl in ("easy", "normal", "hard"):
        act = bot_choose(g, dfn, lvl)
        assert act == {"type": "take"}, f"{lvl}: должен сразу взять, а не крыть: {act}"
        if lvl == "hard":
            cands = _hard_candidates(g, dfn)
            assert all(c["type"] != "defend" for c in cands), \
                f"hard: не должен предлагать частичное покрытие: {cands}"

    # можно покрыть все: заходим двумя семёрками, у защитника две бьющие
    g, atk, dfn = setup()
    g.hands[atk] = [{"suit": "s", "rank": "7", "id": "A7"},
                    {"suit": "c", "rank": "7", "id": "A7b"},
                    {"suit": "h", "rank": "9", "id": "A9"}]
    g.hands[dfn] = [{"suit": "s", "rank": "9", "id": "D9"},
                    {"suit": "c", "rank": "8", "id": "D8"},
                    {"suit": "h", "rank": "6", "id": "D6"}]
    g.apply(atk, {"type": "attack", "cards": ["A7", "A7b"]})
    for lvl in ("easy", "normal", "hard"):
        act = bot_choose(g, dfn, lvl)
        assert act["type"] == "defend", f"{lvl}: должен крыть, а не брать: {act}"
    # после первого покрытия бот всё ещё должен быть готов крыть вторую
    g.apply(dfn, bot_choose(g, dfn, "normal"))
    assert g.phase == "defend" and g.current == dfn
    act2 = bot_choose(g, dfn, "normal")
    assert act2["type"] == "defend", f"после первой карты должен крыть вторую: {act2}"

    # «Хитрец» не должен бросать покрытие на середине (жалоба m12952):
    # заход двумя картами, у защитника есть чем покрыть обе — среди
    # кандидатов нет «взять», и после первого покрытия он покрывает вторую
    g, atk, dfn = setup()
    g.hands[atk] = [{"suit": "s", "rank": "8", "id": "B8"},
                    {"suit": "c", "rank": "8", "id": "B8c"},
                    {"suit": "h", "rank": "6", "id": "B6"}]
    g.hands[dfn] = [{"suit": "s", "rank": "9", "id": "K9"},
                    {"suit": "c", "rank": "9", "id": "K9c"},
                    {"suit": "d", "rank": "6", "id": "K6"},
                    {"suit": "s", "rank": "A", "id": "KA"}]
    g.apply(atk, {"type": "attack", "cards": ["B8", "B8c"]})
    cands = _hard_candidates(g, dfn)
    assert all(c["type"] != "take" for c in cands), \
        f"hard: не должен выбирать «взять», когда может покрыть всё: {cands}"
    assert any(c["type"] == "defend" for c in cands), f"hard: нет покрытия: {cands}"
    for _ in range(2):
        if g.phase != "defend":
            break
        act = bot_choose(g, dfn, "hard")
        assert act["type"] == "defend", f"hard: бросил покрывать: {act}"
        g.apply(dfn, act)
    assert g.phase != "defend" or g.current != dfn, "hard: ход всё ещё у защитника"
    assert all(s["defense"] for s in g.table), f"hard: не покрыл все карты: {g.table}"


def check_bot_levels() -> None:
    """Уровни ботов: все три доигрывают партии без зависаний и дают разную игру."""
    for lvl in ("easy", "normal", "hard"):
        for seed in range(3):
            play_game(3, 36, 1, 3, 2, seed=seed + 900, level=lvl)
    print("уровни ботов: easy/normal/hard доигрывают партии: ok")


def check_log_levels() -> None:
    """Журнал партии: уровень бота в строках ходов, шапка состава и история на всю партию."""
    players = [
        {"id": "a", "name": "Человек", "is_bot": False},
        {"id": "b", "name": "Бот 1", "is_bot": True, "bot_level": "hard"},
        {"id": "c", "name": "Бот 2", "is_bot": True, "bot_level": "normal"},
    ]
    g = DurakGame(players, num_rounds=2, seed=5)
    # шапка состава с уровнями — первая строка журнала партии
    assert g.game_log[0] == (
        "За столом: Человек — человек; Бот 1 — бот, Хитрец; Бот 2 — бот, Обычный."
    ), g.game_log[0]
    assert g._who(0) == "Человек"
    assert g._who(1) == "Бот 1 (Хитрец)"
    assert g._who(2) == "Бот 2 (Обычный)"
    steps = 0
    while not g.finished and steps < 5000:
        steps += 1
        if g.phase == "first":
            g.start_first_turn(); continue
        if g.phase == "linger":
            g.finish_linger(); continue
        if g.phase == "break":
            g.mark_ready(0)   # человек подтверждает следующий кон; боты уже готовы
            continue
        p = g.current
        assert p is not None, g.phase
        action = bot_choose(g, p, g.players[p].get("bot_level") or "normal")
        g.apply(p, action)
    assert g.finished
    # ходы ботов подписаны уровнем
    assert any("Бот 1 (Хитрец) заходит:" in line or "Бот 1 (Хитрец) бьёт" in line
               or "Бот 1 (Хитрец) подкидывает" in line for line in g.game_log), g.game_log[:12]
    assert any("Бот 2 (Обычный)" in line for line in g.game_log)
    # журнал партии не стирается при переходе ко второму кону
    assert any(line.startswith("За столом:") for line in g.game_log)
    assert any("Кон 1." in line for line in g.game_log) and any("Кон 2." in line for line in g.game_log), g.game_log[-10:]
    # весь журнал отдаётся клиенту
    assert len(g.view(0)["game_log"]) == len(g.game_log)
    # события смены управления местом и сложности
    g.set_seat_state(0, False, "easy", stand_in=True)
    assert g.game_log[-1] == "Человек отключился — за его место играет бот (Простак)."
    g.set_seat_state(0, False, None, stand_in=False)
    assert g.game_log[-1] == "Человек вернулся за стол — снова играет сам."
    g.set_seat_state(1, True, "easy")
    assert g.game_log[-1] == "Сложность Бот 1: Хитрец → Простак."
    assert g._who(1) == "Бот 1 (Простак)"
    # место, переведённое в бота, и обратно
    g.set_seat_state(2, True, "hard")
    assert g.game_log[-1] == "Сложность Бот 2: Обычный → Хитрец."
    g.set_seat_state(2, False, None)
    assert g.game_log[-1] == "Бот 2 снова играет сам (место человека)."
    print("журнал партии: уровни ботов, шапка состава и история: ok")


def main() -> int:
    print(f"правила сопоставления: {check_beats()} случаев ok")
    check_throw_priority()
    check_first_move()
    print("приоритет подкидывания у заходившего: ok")
    check_mixed_throw()
    print("подкидывание карт разных достоинств: ok")
    check_break()
    print("пауза между конами и подтверждение: ok")
    check_linger()
    check_durak_hand()
    print("карты Дурака в итогах кона: ok")
    check_seat_limit()
    print("предел в восемь игроков: ok")
    check_took_mark()
    print("метка «взял карты»: ok")
    check_defaults()
    print("настройки по умолчанию: приоритет заходящего, цена 10: ok")
    check_throw_modes()
    print("режимы подкидывания: ok")
    check_draw_report()
    print("добор из колоды: сервер сообщает кому и сколько: ok")
    check_bot_cover_first()
    print("бот оценивает покрытие всех карт до защиты: ok")
    check_hard_throw_no_points()
    print("хитрец рассматривает подкидывание любых допустимых карт: ok")
    check_known_cards()
    print("карточный учёт: засветка, забор карт и уход карты с руки: ok")
    check_sample_worlds_known()
    print("сэмплирование раздач учитывает открытые карты на руках: ok")
    check_normal_throw()
    check_hard_attack_debut()
    print("обычный: в дебюте только пустые некозыри, в эндшпиле — все: ok")
    check_bot_levels()
    check_log_levels()
    configs = [
        (2, 36, 1, 5, 2),
        (2, 52, 1, 5, 1),
        (3, 36, 1, 6, 3),
        (3, 52, 1, 4, 2),
        (4, 36, 1, 10, 2),
        (4, 52, 1, 8, 2),
        (5, 36, 1, 6, 2),
        (6, 36, 1, 6, 2),
        (4, 36, 2, 4, 1),
        (3, 52, 2, 3, 2),
    ]
    total = 0
    total_steps = 0
    for (n, ds, nd, nr, mult) in configs:
        per = 200 if n <= 3 else 100
        for s in range(per):
            _, steps = play_game(n, ds, nd, nr, mult, seed=s * 7 + n)
            total += 1
            total_steps += steps
    # тот же прогон во втором режиме подкидывания: боты не должны зациклиться
    prio = 0
    for seed in range(120):
        play_game(3, 36, 1, 4, 2, seed=seed + 5000, throw_mode="priority")
        prio += 1
    print(f"режим «с приоритетом заходящего»: {prio} партий бот-в-бота без зависаний")
    print(f"OK: {total} партий сыграно, в среднем {total_steps/total:.0f} действий на партию")
    return 0


if __name__ == "__main__":
    sys.exit(main())
