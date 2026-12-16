#!/usr/bin/env python3
"""Тест журнала партии через WebSocket (TestClient, без реального порта).

Проверяет, что журнал партии (`state.game_log`) содержит:
* шапку состава стола с уровнями ботов;
* ходы ботов с уровнем после имени («Бот 1 (Хитрец) заходит…»);
* строку о смене сложности бота во время партии;
* строки о передаче места человеку-боту и возврате управления;
* историю всей партии, а не только текущего кона.

Запуск: ./.venv/bin/python tools/log_test.py
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("DURAK_MIN_BOT_DELAY", "0.02")

from starlette.testclient import TestClient

from server import app as app_module
from server.app import app
import server.engine as engine_mod

engine_mod.FIRST_SECONDS = 0.05
engine_mod.LINGER_SECONDS = 0.05
from server.security import RateLimiter  # noqa: E402


class _Permissive(RateLimiter):
    def allow(self, key: str, rule: tuple[int, float]) -> bool:  # noqa: ARG002
        return True


app_module.limiter = _Permissive()


def human_move(state: dict) -> dict | None:
    if state.get("finished"):
        return None
    if state.get("phase") == "break":
        return {"type": "ready"}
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
        ws.send_json({"type": "create_room", "name": "Рус",
                      "settings": {"bot_delay": 0.02, "num_rounds": 2}})
        w = ws.receive_json()
        assert w["type"] == "welcome", w
        my_sid = w["sid"]
        ws.receive_json()  # room

        ws.send_json({"type": "add_bot"})
        ws.send_json({"type": "add_bot"})
        room = None
        for _ in range(40):
            m = ws.receive_json()
            if m.get("type") == "room" and len(m["room"]["players"]) == 3:
                room = m["room"]
                break
        assert room, "не дождались комнаты с двумя ботами"
        bots = [p for p in room["players"] if p["is_bot"]]
        # первому боту — Хитрец, второму — Обычный
        ws.send_json({"type": "set_bot_level", "sid": bots[0]["sid"], "level": "hard"})
        for _ in range(20):
            if ws.receive_json().get("type") == "room":
                break
        ws.send_json({"type": "start_game"})

        lines: list[str] = []
        stage = 0          # 0 — играем; 1 — ждём строку смены уровня; 2 — ждём подмену;
                           # 3 — ждём возврат; 4 — дальше играем
        header = None
        over = None
        states = 0
        for _ in range(6000):
            msg = ws.receive_json()
            t = msg["type"]
            if t == "error":
                print("ERROR:", msg["message"], file=sys.stderr)
                return 2
            if t == "game_over":
                over = msg
                break
            if t != "state":
                continue
            states += 1
            gl = msg.get("game_log") or []
            if header is None:
                header = list(gl)
            for line in gl:
                if line not in lines:
                    lines.append(line)
            if stage == 0 and states > 3:
                stage = 1
                ws.send_json({"type": "set_bot_level", "sid": bots[0]["sid"], "level": "easy"})
                continue
            if stage == 1 and any(x.startswith("Сложность Бот 1:") for x in gl):
                stage = 2
                ws.send_json({"type": "toggle_bot", "sid": my_sid, "is_bot": True})
                continue
            if stage == 2 and any("теперь под управлением компьютера" in x for x in gl):
                stage = 3
                ws.send_json({"type": "toggle_bot", "sid": my_sid, "is_bot": False})
                continue
            if stage == 3 and any("снова играет сам" in x for x in gl):
                stage = 4
            move = human_move(msg)
            if move:
                ws.send_json({"type": "action", "action": move})
        if over is None:
            print("партия не завершилась", file=sys.stderr)
            return 3

        text = "\n".join(lines)
        print("---- шапка ----")
        print(header[0] if header else "(нет)")
        print("---- строки про ботов и смену управления ----")
        for x in lines:
            if "Бот" in x or "под управлением" in x or "снова играет" in x or "Сложность" in x:
                print(" ", x)
        assert header, "нет game_log"
        assert header[0] == ("За столом: Рус — человек; Бот 1 — бот, Хитрец; "
                             "Бот 2 — бот, Обычный."), header[0]
        assert "Бот 1 (Хитрец) " in text, text[:800]
        assert "Бот 2 (Обычный) " in text, text[:800]
        assert "Сложность Бот 1: Хитрец → Простак." in text, "смена сложности не попала в журнал"
        assert "Рус теперь под управлением компьютера (Обычный)." in text, "передача места боту не в журнале"
        assert "Рус снова играет сам (место человека)." in text, "возврат управления не в журнале"
        assert any("Кон 2." in x for x in lines) and any("Кон 1." in x for x in lines), "журнал не на всю партию"
        print(f"OK: {states} состояний, строк журнала {len(lines)}, конов={len(over['results'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
