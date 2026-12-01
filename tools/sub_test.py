#!/usr/bin/env python3
"""Сквозной тест ПОДМЕНЫ игрока ботом на живом сервере.

Поднимает uvicorn, открывает два WebSocket-соединения (два «человека») на
одном столе, ведёт партию, затем ОБРЫВАЕТ соединение одного игрока и
проверяет, что партия продолжается: за отключённое место играет бот.
После этого игрок возвращается по сохранённому токену и снова получает
своё место.

Запуск: PYTHONPATH=. ./.venv/bin/python tools/sub_test.py
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
import urllib.request

import websockets

PORT = 8137
BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def policy(state: dict):
    if state.get("finished"):
        return None
    if state.get("phase") in ("break", "first"):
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


async def pump(ws, name, box, stop, disconnect_after=None):
    """Читает сообщения, ходит по политике, копит состояния в box.

    Ходит не более одного раза на свой ход: после отправки действия ждёт
    состояние, где ход уже не наш (действие принято). Это исключает гонку,
    когда клиент отвечает на устаревшее состояние и получает «Сейчас не ваш ход».
    """
    awaiting = False
    try:
        while not stop.is_set():
            msg = await asyncio.wait_for(ws.recv(), timeout=15)
            data = json.loads(msg)
            if data.get("type") == "error":
                box["errors"].append(data["message"])
            elif data.get("type") == "state":
                box["states"].append(data)
                if disconnect_after and len(box["states"]) >= disconnect_after:
                    break
                if state_turn_mine(data):
                    if not awaiting:
                        awaiting = True
                        move = policy(data)
                        if move:
                            await ws.send(json.dumps({"type": "action", "action": move}))
                else:
                    awaiting = False
            elif data.get("type") == "game_over":
                box["over"] = data
                break
    except (asyncio.TimeoutError, websockets.ConnectionClosed) as exc:
        box["closed"] = repr(exc)


def state_turn_mine(state: dict) -> bool:
    if state.get("finished"):
        return False
    if state.get("phase") in ("break", "first"):
        # паузу и показ младшего козыря подтверждает любой человек за столом
        ready = (state.get("legal") or {}).get("ready") or {}
        return bool(ready.get("can_ready"))
    return state.get("current") == state.get("you")


async def main() -> int:
    env = dict(os.environ, PYTHONPATH=BASE,
               DURAK_MIN_BOT_DELAY="0.02")  # тесты не ждут ботов
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "server.app:app", "--port", str(PORT), "--log-level", "warning"],
        cwd=BASE, env=env,
    )
    try:
        for _ in range(60):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/health", timeout=1) as r:
                    if r.status == 200:
                        break
            except Exception:
                time.sleep(0.2)
        else:
            print("сервер не поднялся", file=sys.stderr)
            return 1

        async with websockets.connect(f"ws://127.0.0.1:{PORT}/ws") as a, \
                   websockets.connect(f"ws://127.0.0.1:{PORT}/ws") as b:
            await a.send(json.dumps({"type": "create_room", "name": "Аня",
                                     "settings": {"bot_delay": 0.25, "num_rounds": 3}}))
            aw = json.loads(await a.recv())
            await a.recv()  # room
            code = aw["room"]

            await b.send(json.dumps({"type": "join_room", "room": code, "name": "Боря"}))
            await b.recv()  # welcome
            await b.recv()  # room

            await a.send(json.dumps({"type": "start_game"}))

            box_a = {"states": [], "errors": []}
            box_b = {"states": [], "errors": []}
            stop = asyncio.Event()

            task_a = asyncio.create_task(pump(a, "a", box_a, stop, disconnect_after=6))
            task_b = asyncio.create_task(pump(b, "b", box_b, stop))

            await asyncio.wait_for(task_a, timeout=30)   # Аня «пропала» после 6 состояний
            states_before = len(box_b["states"])
            await a.close()                              # обрыв соединения

            # партия должна продолжаться без Ани — за её место играет бот
            for _ in range(200):
                await asyncio.sleep(0.1)
                if box_b.get("over") or len(box_b["states"]) > states_before + 6:
                    break
            advanced = len(box_b["states"]) - states_before
            print(f"после обрыва Ани Боря получил ещё {advanced} состояний (без действий Ани)")

            # Аня возвращается по токену
            async with websockets.connect(f"ws://127.0.0.1:{PORT}/ws") as a2:
                await a2.send(json.dumps({"type": "join_room", "room": code,
                                          "token": aw["token"], "name": "Аня"}))
                wel = json.loads(await a2.recv())
                st = json.loads(await a2.recv())
                while st.get("type") != "state":
                    st = json.loads(await a2.recv())
                print(f"Аня вернулась: sid={wel['sid'][:4]}…, рука={len(st['hand'])} карт, "
                      f"состояние={'партия окончена' if st['finished'] else 'идёт'}")

            stop.set()
            task_b.cancel()
            await asyncio.gather(task_b, return_exceptions=True)

            ok = advanced > 0 and not box_b["errors"] and not box_a["errors"]
            print("ошибки A:", box_a["errors"], "B:", box_b["errors"])
            print("PASS" if ok else "FAIL")
            return 0 if ok else 2
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
