#!/usr/bin/env python3
"""Регрессия: между конами игра ждёт подтверждения игроков (или минуту).

Жалоба: таблица итогов кона ещё висит, а следующий кон уже начался. Теперь
после кона движок встаёт на паузу; новый кон начинается, когда все люди
за столом подтвердили («Начать следующий кон») или когда вышло время паузы.

Тест проверяет оба пути через протокол:
  1) без подтверждения кон начинается сам по таймауту;
  2) после подтверждения кон начинается сразу, не дожидаясь таймаута.

Запуск: ./.venv/bin/python tools/break_test.py
"""
from __future__ import annotations

import os
import sys

# запускаем из корня проекта и без PYTHONPATH
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("DURAK_MIN_BOT_DELAY", "0.02")
import time

from starlette.testclient import TestClient

from server import app as app_module
from server.app import app, manager
import server.engine as engine_mod
engine_mod.FIRST_SECONDS = 0.05  # в тестах не ждём трёх секунд показа
engine_mod.LINGER_SECONDS = 0.05  # и паузы перед итогами кона
from server.security import RateLimiter


class _Permissive(RateLimiter):
    def allow(self, key: str, rule: tuple[int, float]) -> bool:  # noqa: ARG002
        return True


app_module.limiter = _Permissive()

SHORT_BREAK = 1.2   # для теста: пауза 1.2 с вместо минуты


def human_move(state: dict) -> dict | None:
    if state.get("finished") or state.get("phase") == "break":
        return None
    if state.get("phase") == "first":
        return None  # показ младшего козыря идёт сам по времени
    if state.get("current") != state.get("you"):
        return None
    phase = state["phase"]
    if phase == "attack":
        ranks = state["legal"]["attack"]["ranks"]
        return {"type": "attack", "cards": [next(iter(ranks.values()))[0]]}
    if phase == "defend":
        return {"type": "take"}
    if phase == "throw":
        return {"type": "pass"}
    return None


def main() -> int:
    client = TestClient(app)
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "create_room", "name": "Тестер", "room_name": "Пауза",
                      "settings": {"bot_delay": 0.01, "num_rounds": 3}})
        welcome = ws.receive_json()
        assert welcome["type"] == "welcome", welcome
        room_id = welcome["room"]
        ws.receive_json()                       # лобби
        for _ in range(2):
            ws.send_json({"type": "add_bot"})
            ws.receive_json()
        ws.send_json({"type": "start_game"})

        breaks: list[dict] = []
        tuned = False
        over = None
        for _ in range(4000):
            msg = ws.receive_json()
            if msg["type"] == "error":
                print("ERROR:", msg["message"], file=sys.stderr)
                return 2
            if msg["type"] == "game_over":
                over = msg
                break
            if msg["type"] != "state":
                continue
            if not tuned:
                # сокращаем паузу: проверяем механику таймера, а не минуту ожидания
                room = manager.rooms.get(room_id)
                if room is not None and room.game is not None:
                    room.game.break_seconds = SHORT_BREAK
                    tuned = True
            phase = msg.get("phase")
            if phase == "break":
                if not breaks or breaks[-1]["round_no"] != msg["round_no"]:
                    breaks.append({"round_no": msg["round_no"],
                                   "waiting": msg.get("waiting") or [],
                                   "left": msg.get("break_left"),
                                   "at": time.monotonic(), "confirmed": False,
                                   "started": None})
                cur = breaks[-1]
                assert "Тестер" in cur["waiting"], f"в ждущих нет человека: {cur['waiting']}"
                assert cur["left"] > 0, "пауза нулевой длины"
                # первую паузу не подтверждаем — она должна кончиться сама
                if len(breaks) >= 2 and not cur["confirmed"]:
                    cur["confirmed"] = True
                    ws.send_json({"type": "action", "action": {"type": "ready"}})
                continue
            if phase in ("attack", "defend", "throw") and breaks and breaks[-1]["started"] is None:
                cur = breaks[-1]
                cur["started"] = time.monotonic() - cur["at"]
                how = "подтверждение" if cur["confirmed"] else "таймаут"
                print(f"кон {cur['round_no']}: {how}, новый кон через {cur['started']:.2f} с")
            move = human_move(msg)
            if move:
                ws.send_json({"type": "action", "action": move})
        if over is None:
            print("партия не завершилась", file=sys.stderr)
            return 3

    if len(breaks) < 2:
        print(f"FAIL: пауз между конами не было: {breaks}", file=sys.stderr)
        return 4
    by_timeout = [b for b in breaks if not b["confirmed"]]
    by_ready = [b for b in breaks if b["confirmed"]]
    if not by_timeout or by_timeout[0]["started"] is None:
        print("FAIL: не проверили запуск кона по таймауту", file=sys.stderr)
        return 5
    if by_timeout[0]["started"] < SHORT_BREAK * 0.8:
        print(f"FAIL: кон начался через {by_timeout[0]['started']:.2f} с, "
              f"не дождавшись паузы {SHORT_BREAK} с", file=sys.stderr)
        return 6
    if not by_ready or by_ready[0]["started"] is None:
        print("FAIL: не проверили запуск кона после подтверждения", file=sys.stderr)
        return 7
    if by_ready[0]["started"] >= SHORT_BREAK:
        print(f"FAIL: после подтверждения кон ждал {by_ready[0]['started']:.2f} с", file=sys.stderr)
        return 8
    print(f"OK: пауз={len(breaks)}, конов={len(over['results'])}, "
          f"сумма балансов={round(sum(over['balances']), 6)}")
    assert abs(sum(over["balances"])) < 1e-6, over["balances"]
    assert abs(sum(over["money"])) < 0.01, over["money"]
    print("PASS: новый кон не начинается, пока висит таблица кона")
    return 0


if __name__ == "__main__":
    sys.exit(main())
