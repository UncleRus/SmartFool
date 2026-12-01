#!/usr/bin/env python3
"""Регрессия: право подкидывать переходит к другому игроку только по «пасу».

Жалоба игроков: человек заходит одной картой, защитник её бьёт, и карты
начинает подкидывать следующий по кругу бот, хотя человек «пас» не говорил.
Правила (V): подкидывание идёт по кругу, первым подкидывает сделавший заход,
а ход переходит дальше только после «паса».

Тест играет стол «человек + 2 бота» через протокол и на каждом отбое
проверяет, кому досталось право подкидывать.

Запуск: ./.venv/bin/python tools/throw_test.py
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
    def allow(self, key: str, rule: tuple[int, float]) -> bool:  # noqa: ARG002
        return True


app_module.limiter = _Permissive()


def main() -> int:
    client = TestClient(app)
    good = bad = 0
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "create_room", "name": "Тестер", "room_name": "Приоритет",
                      "settings": {"bot_delay": 0.01, "num_rounds": 3}})
        welcome = ws.receive_json()
        assert welcome["type"] == "welcome", welcome
        ws.receive_json()          # лобби
        for _ in range(2):
            ws.send_json({"type": "add_bot"})
            ws.receive_json()
        ws.send_json({"type": "start_game"})

        i_passed = False
        over = None
        for _ in range(20000):
            msg = ws.receive_json()
            if msg["type"] == "error":
                print("ERROR:", msg["message"], file=sys.stderr)
                return 2
            if msg["type"] == "game_over":
                over = msg
                break
            if msg["type"] != "state":
                continue
            st = msg
            if st.get("finished"):
                continue
            if st.get("phase") == "first":
                continue  # показ младшего козыря идёт сам по времени
            if st.get("phase") == "break":
                # пауза или показ младшего козыря: подтверждаем
                ws.send_json({"type": "action", "action": {"type": "ready"}})
                continue
            mine = st["current"] == st["you"]
            phase = st["phase"]

            # отбой случился, я подкидывал и не говорил «пас» — право моё
            if phase == "throw" and st["attacker"] == st["you"] and st["table"] and not i_passed:
                if mine:
                    good += 1
                else:
                    bad += 1
                    print("НАРУШЕНИЕ: подкидывает", st["players"][st["current"]]["name"],
                          "хотя заходивший «пас» не говорил", file=sys.stderr)

            if not mine:
                continue
            if phase == "attack":
                ranks = st["legal"]["attack"]["ranks"]
                cid = next(iter(ranks.values()))[0]
                ws.send_json({"type": "action", "action": {"type": "attack", "cards": [cid]}})
                i_passed = False
            elif phase == "defend":
                ws.send_json({"type": "action", "action": {"type": "take"}})
            elif phase == "throw":
                ranks = st["legal"]["throw"]["ranks"]
                if ranks and good < 12:
                    cid = next(iter(ranks.values()))[0]
                    ws.send_json({"type": "action", "action": {"type": "throw", "cards": [cid]}})
                    i_passed = False
                else:
                    ws.send_json({"type": "action", "action": {"type": "pass"}})
                    i_passed = True
        if over is None:
            print("партия не завершилась", file=sys.stderr)
            return 3
    print(f"отбоев с сохранённым правом подкидывания: {good}, нарушений: {bad}")
    if bad:
        print("FAIL: право подкидывания уходило другому игроку без «паса»")
        return 1
    if good == 0:
        print("FAIL: ни одного отбоя не проверили — тест ничего не доказал")
        return 4
    print("PASS: подкидывает тот, кто не сказал «пас»")
    return 0


if __name__ == "__main__":
    sys.exit(main())
