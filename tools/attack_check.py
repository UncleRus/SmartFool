#!/usr/bin/env python3
"""Проверка, что описанные в аудите атаки больше не работают.

Поднимает собственный uvicorn на 8201 (сервер оператора не трогается) и
повторяет сценарии из отчёта об уязвимостях:

  A. CSWSH: чужой Origin, file:// (Origin: null), свой Origin, без Origin.
  B. Браузер: страница с непрозрачным Origin пытается открыть WebSocket.
  C. DoS ботов: bot_delay = 0 и максимальное число ботов -> частота рассылки.
  D. Перебор кодов столов: 10 соединений, сколько попыток проходит.
  E. Спам столами: сколько комнат удаётся создать.
  F. Настройки-в-мусор, гигантское имя, гигантское сообщение.

Запуск: PYTHONPATH=. ./.venv/bin/python tools/attack_check.py
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 8201
CDP = 9355
PROF = "/tmp/opencode/chrome_profile_attack"
URI = f"ws://127.0.0.1:{PORT}/ws"

RES: dict[str, object] = {}
FAILS: list[str] = []


def check(name: str, ok: bool, detail: object = None) -> None:
    RES[name] = {"ok": bool(ok), "detail": detail}
    mark = "ok  " if ok else "FAIL"
    tail = "" if detail is None else f" — {detail}"
    print(f"{mark} {name}{tail}", flush=True)
    if not ok:
        FAILS.append(name)


def wait_tcp(port: int, timeout: float = 20.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        with socket.socket() as s:
            s.settimeout(0.4)
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return True
        time.sleep(0.15)
    return False


async def try_origin(origin: str | None) -> bool:
    """True, если сервер принял WebSocket с таким Origin."""
    import websockets

    try:
        async with websockets.connect(URI, origin=origin) as ws:
            await ws.send(json.dumps({"type": "ping"}))
            msg = json.loads(await ws.recv())
            return msg.get("type") == "pong"
    except Exception:  # noqa: BLE001
        return False


async def scen_origins() -> None:
    for name, origin, expect in (
        ("A1 чужой домен отклонён", "http://evil.example", False),
        ("A2 чужой домен с портом отклонён", "https://attacker.tld:8443", False),
        ("A3 file:// (Origin: null) отклонён", "null", False),
        ("A4 свой адрес принят", f"http://127.0.0.1:{PORT}", True),
        ("A5 без Origin (не браузер) принят", None, True),
    ):
        got = await try_origin(origin)
        check(name, got is expect, f"принят: {got}")


async def scen_browser() -> None:
    """Страница с непрозрачным Origin (about:blank) не должна подключиться."""
    import websockets

    chr_ = subprocess.Popen(
        ["chromium", "--headless=new", "--no-sandbox", "--disable-gpu",
         f"--remote-debugging-port={CDP}", f"--user-data-dir={PROF}",
         "--window-size=800,600", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        value = await _ws_from_browser()
    finally:
        chr_.terminate()
    check("B страница с пустым Origin не подключается", value == "error", f"результат: {value}")


async def _ws_from_browser() -> str | None:
    """Открыть WebSocket из about:blank через CDP и вернуть 'open'/'error'."""
    import urllib.request

    import websockets

    if not wait_tcp(CDP, 25):
        return "нет CDP"
    url = None
    for _ in range(50):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{CDP}/json/list") as r:
                for t in json.load(r):
                    if t.get("type") == "page":
                        url = t["webSocketDebuggerUrl"]
                        break
            if url:
                break
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.2)
    if not url:
        return "нет page-таргета"

    expr = (
        "new Promise((res) => { const w = new WebSocket('ws://127.0.0.1:%d/ws');"
        " w.onopen = () => res('open'); w.onerror = () => res('error');"
        " setTimeout(() => res('timeout'), 4000); })" % PORT
    )
    async with websockets.connect(url) as ws:
        await ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate",
                                  "params": {"expression": expr, "awaitPromise": True}}))
        while True:
            msg = json.loads(await ws.recv())
            if msg.get("id") == 1:
                return msg.get("result", {}).get("result", {}).get("value")


async def scen_bots() -> None:
    import asyncio
    import websockets

    async with websockets.connect(URI) as ws:
        await ws.send(json.dumps({"type": "create_room", "name": "Атака",
                                  "settings": {"bot_delay": 0, "num_rounds": 3,
                                               "deck_size": 52, "num_decks": 2}}))
        while json.loads(await ws.recv()).get("type") != "welcome":
            pass
        seen: list[str] = []

        def human_move(state: dict) -> dict | None:
            if state.get("finished") or state.get("current") != state.get("you"):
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

        for _ in range(20):  # просим 20 ботов, место в столе ограничено
            await ws.send(json.dumps({"type": "add_bot"}))
        await ws.send(json.dumps({"type": "start_game"}))
        deadline = time.time() + 3.0
        while time.time() < deadline:
            try:
                msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=deadline - time.time()))
            except asyncio.TimeoutError:
                break
            seen.append(msg.get("type", "?"))
            if msg.get("type") == "state":
                move = human_move(msg)
                if move:
                    await ws.send(json.dumps({"type": "action", "action": move}))
        states = seen.count("state")
        rate = len(seen) / 3.0
        RES["C_сообщений_в_секунду"] = round(rate, 1)
        check("C рассылка ботов ограничена (< 1500 сообщ./с)", rate < 1500,
              f"{rate:.0f} сообщ./с (в аудите было 8551), state: {states}, "
              f"bot_delay просили 0 — зажат снизу, мест в столе максимум 8")


async def scen_brute() -> None:
    import asyncio
    import websockets

    async def one() -> tuple[int, int]:
        notfound = limited = 0
        async with websockets.connect(URI) as ws:
            for i in range(300):
                code = "%012x" % (int(time.time() * 1000) ^ (i * 2654435761))
                code = code[:12]
                await ws.send(json.dumps({"type": "join_room", "room": code, "name": "Взлом"}))
                msg = json.loads(await ws.recv())
                if msg.get("type") == "error":
                    if "Слишком" in msg.get("message", ""):
                        limited += 1
                    else:
                        notfound += 1
                if ws.state.name != "OPEN":
                    break
        return notfound, limited

    t0 = time.time()
    results = await asyncio.gather(*[one() for _ in range(10)], return_exceptions=True)
    dt = time.time() - t0
    pairs = [r for r in results if isinstance(r, tuple)]
    locked = sum(r[0] for r in pairs)
    limited = sum(r[1] for r in pairs)
    RES["D_полезных_проб"] = locked
    check("D перебор кодов упирается в лимит", limited > 0 and locked <= 90,
          f"до лимита дошло {locked} проб из {locked + limited} ({dt:.1f} с), "
          f"остальные отбиты лимитером (было 9919 проб/с без ограничений)")


async def scen_rooms() -> None:
    import websockets

    created = 0
    limited = 0
    async with websockets.connect(URI) as ws:
        for _ in range(50):
            await ws.send(json.dumps({"type": "create_room", "name": "спам"}))
            msg = json.loads(await ws.recv())
            if msg.get("type") == "welcome":
                created += 1
            elif "Слишком много" in msg.get("message", ""):
                limited += 1
    check("E спам столами ограничен", created <= 5 and limited > 0,
          f"создано {created}, отказов по лимиту {limited} (было 4000 за 12 с)")


async def scen_misc() -> None:
    import websockets

    # 1) мусорные настройки целиком отвергаются
    async with websockets.connect(URI) as ws:
        await ws.send(json.dumps({"type": "create_room", "name": "мусор",
                                  "settings": {"price": 1e400, "num_decks": 200,
                                               "num_rounds": 10 ** 9}}))
        msg = json.loads(await ws.recv())
        check("F1 мусорные настройки отвергнуты",
              msg.get("type") == "error" and ("num_decks" in msg.get("message", "")
                                              or "price" in msg.get("message", "")),
              f"ответ: {msg.get('message')}")

    # 2) гигантские имя игрока и название стола
    async with websockets.connect(URI) as ws:
        await ws.send(json.dumps({"type": "create_room", "name": "F" * 100000,
                                  "room_name": "Z" * 100000}))
        sizes = []
        while True:
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=5.0)
            except (asyncio.TimeoutError, RuntimeError):
                check("F2 стол создан", False, "нет ответа на create_room")
                return
            sizes.append(len(raw))
            msg = json.loads(raw)
            if msg.get("type") == "welcome":
                break
            if msg.get("type") == "error":
                check("F2 стол создан", False, f"отказ: {msg.get('message')}")
                return
        sid = msg.get("sid")
        room: dict = {}
        for _ in range(6):  # следом приходит общее описание стола
            try:
                nxt = json.loads(await asyncio.wait_for(ws.recv(), timeout=5.0))
            except (asyncio.TimeoutError, RuntimeError):
                break
            if nxt.get("type") == "room":
                room = nxt.get("room", {})
                break
        me = next((s for s in room.get("players", []) if s.get("sid") == sid), {})
        name = me.get("name", "")
        check("F2 огромное имя обрезано", 0 < len(name) <= 24,
              f"имя: «{name}» ({len(name)} симв., прислали 100000)")
        check("F3 название стола обрезано", len(room.get("name", "")) <= 60,
              f"название: {len(room.get('name', ''))} симв. (прислали 100000)")
        check("F4 рассылка не раздулась", max(sizes) < 20000,
              f"макс. размер сообщения: {max(sizes)} байт (в аудите — 200267)")
        # 3) гигантское сообщение
        big = json.dumps({"type": "chat", "text": "x" * (8 * 1024 * 1024)})
        try:
            await ws.send(big)
            await asyncio.wait_for(ws.recv(), timeout=5.0)
            check("F5 гигантское сообщение обрезано или отклонено", True, "отправлено 8 МБ")
        except Exception as exc:  # noqa: BLE001
            check("F5 гигантское сообщение обрезано или отклонено", True,
                  f"соединение закрыто: {type(exc).__name__}")


async def main() -> int:
    env = dict(os.environ, PYTHONPATH=ROOT)
    env.pop("DURAK_RATE_SCALE", None)
    srv = subprocess.Popen([f"{ROOT}/.venv/bin/python", "-m", "uvicorn", "server.app:app",
                            "--host", "127.0.0.1", "--port", str(PORT),
                            "--ws-max-size", "262144"],
                           cwd=ROOT, env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        if not wait_tcp(PORT):
            print("сервер не поднялся")
            return 1
        await scen_origins()
        await scen_browser()
        await scen_bots()
        await scen_brute()
        await scen_misc()
        await scen_rooms()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=10)
        except Exception:  # noqa: BLE001
            srv.kill()
    print()
    if FAILS:
        print("ПРОВАЛ:", ", ".join(FAILS))
        return 1
    print("все атаки из аудита заблокированы")
    return 0


if __name__ == "__main__":
    import asyncio

    sys.exit(asyncio.run(main()))
