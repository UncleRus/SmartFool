#!/usr/bin/env python3
"""Сквозной тест протокола через TestClient (без реального порта).

Создаёт стол, добавляет бота, запускает партию и играет «человеком» по
простейшей стратегии, пока бот-соперник не проиграет.  Проверяет, что
партия завершается, журналы доходят и суммы балансов/денег нулевые.

Запуск: ./.venv/bin/python tools/ws_test.py
"""
from __future__ import annotations

import os
import sys

# запускаем из корня проекта и без PYTHONPATH
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("DURAK_MIN_BOT_DELAY", "0.02")

from starlette.testclient import TestClient

from server import app as app_module
from server.app import app
import server.engine as engine_mod
engine_mod.FIRST_SECONDS = 0.05  # в тестах не ждём трёх секунд показа
engine_mod.LINGER_SECONDS = 0.05  # и паузы перед итогами кона
from server.security import RateLimiter


class _Permissive(RateLimiter):
    """Тест ходит без задержек; ограничение частоты проверяется в tools/sec_test.py."""

    def allow(self, key: str, rule: tuple[int, float]) -> bool:  # noqa: ARG002
        return True


app_module.limiter = _Permissive()


def human_move(state: dict) -> dict | None:
    if state.get("finished"):
        return None
    if state.get("phase") == "break":
        # пауза между конами: подтверждаем
        return {"type": "ready"}
    if state.get("current") != state.get("you"):
        return None
    phase = state["phase"]
    if phase == "attack":
        ranks = state["legal"]["attack"]["ranks"]
        cid = next(iter(ranks.values()))[0]
        return {"type": "attack", "cards": [cid]}
    if phase == "defend":
        return {"type": "take"}
    if phase == "throw":
        return {"type": "pass"}
    return None


def main() -> int:
    client = TestClient(app)
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "create_room", "name": "Тестер", "room_name": "Тест",
                      "settings": {"bot_delay": 0.02, "num_rounds": 4}})
        welcome = ws.receive_json()
        assert welcome["type"] == "welcome", welcome
        room_id = welcome["room"]
        # лобби-состояние
        ws.receive_json()
        ws.send_json({"type": "add_bot"})
        ws.receive_json()
        ws.send_json({"type": "start_game"})

        states = 0
        over = None
        for _ in range(4000):
            msg = ws.receive_json()
            if msg["type"] == "error":
                print("ERROR:", msg["message"], file=sys.stderr)
                return 2
            if msg["type"] == "game_over":
                over = msg
                break
            if msg["type"] == "state":
                states += 1
                move = human_move(msg)
                if move:
                    ws.send_json({"type": "action", "action": move})
        if over is None:
            print("партия не завершилась", file=sys.stderr)
            return 3
        print(f"OK: room={room_id}, состояний={states}, конов={len(over['results'])}")
        print("scores :", over["scores"])
        print("balances:", [round(b, 2) for b in over["balances"]])
        print("money   :", over["money"])
        assert abs(sum(over["balances"])) < 1e-6, over["balances"]
        assert abs(sum(over["money"])) < 0.01, over["money"]
        assert len(over["results"]) == 4, len(over["results"])
        print("все проверки пройдены")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
