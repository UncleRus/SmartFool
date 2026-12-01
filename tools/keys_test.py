#!/usr/bin/env python3
"""Клавиатура: игра должна реагировать только на строго определённые клавиши.

Проверяется на живой странице в headless Chromium:
  * PrintScreen, F1, Insert, NumLock, F12, буквы, цифры, пробел — ноль реакций
    (ни изменений в интерфейсе, ни сообщений на сервер);
  * положительный контроль: Escape закрывает открытое окно правил.

Запуск: PYTHONPATH=. .venv/bin/python tools/keys_test.py
"""
import asyncio
import json
import os
import subprocess
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = int(os.environ.get("KEYS_PORT", "8903"))
CDP = int(os.environ.get("KEYS_CDP", "9358"))
PROF = os.environ.get("KEYS_PROFILE", "/tmp/opencode/chrome_profile_keys")

# клавиши, на которые игра не имеет права реагировать
FOREIGN_KEYS = [
    ("PrintScreen", "PrintScreen", 44),
    ("F1", "F1", 112),
    ("Insert", "Insert", 45),
    ("NumLock", "NumLock", 144),
    ("F12", "F12", 123),
    ("a", "KeyA", 65),
    ("1", "Digit1", 49),
    (" ", "Space", 32),
]


class Page:
    def __init__(self, ws):
        self.ws = ws
        self.n = 0

    async def send(self, method, **params):
        self.n += 1
        await self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        while True:
            msg = json.loads(await self.ws.recv())
            if msg.get("id") == self.n:
                return msg

    async def js(self, expr):
        r = await self.send("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
        return r.get("result", {}).get("result", {}).get("value")

    async def key(self, name, code, vk):
        await self.send("Input.dispatchKeyEvent", type="rawKeyDown", key=name, code=code,
                        windowsVirtualKeyCode=vk, nativeVirtualKeyCode=vk)
        await self.send("Input.dispatchKeyEvent", type="keyUp", key=name, code=code,
                        windowsVirtualKeyCode=vk, nativeVirtualKeyCode=vk)


INSTRUMENT = r"""
(() => {
  window.__muts = 0;
  window.__sent = [];
  const ob = new MutationObserver((list) => { window.__muts += list.length; });
  ob.observe(document.getElementById("status"), {childList: true, characterData: true, subtree: true});
  ob.observe(document.getElementById("table"), {childList: true, subtree: true});
  ob.observe(document.body, {attributes: true, attributeFilter: ["class"]});
  const real = window.send;
  window.send = (m) => { window.__sent.push(m && m.type); return real(m); };
  return "ok";
})()
"""


async def main():
    import websockets

    env = dict(os.environ, PYTHONPATH=ROOT)
    srv = subprocess.Popen([f"{ROOT}/.venv/bin/uvicorn", "server.app:app", "--host", "127.0.0.1",
                            "--port", str(PORT), "--no-server-header", "--ws-max-size", "262144"],
                           cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    chr_ = None
    failures = []
    try:
        for _ in range(150):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/health", timeout=1):
                    break
            except Exception:
                time.sleep(0.2)

        chr_ = subprocess.Popen(["chromium", "--headless=new", "--no-sandbox", "--disable-gpu",
                                 f"--remote-debugging-port={CDP}", f"--user-data-dir={PROF}",
                                 "--window-size=1400,900", f"http://127.0.0.1:{PORT}/"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        url = None
        for _ in range(150):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{CDP}/json/list", timeout=1) as r:
                    for t in json.load(r):
                        if t.get("type") == "page" and str(PORT) in t.get("url", ""):
                            url = t["webSocketDebuggerUrl"]
                            break
            except Exception:
                pass
            if url:
                break
            time.sleep(0.2)
        assert url, "нет CDP-таргета"

        async with websockets.connect(url, max_size=64 * 1024 * 1024) as ws:
            p = Page(ws)
            await p.send("Page.enable")
            await p.send("Runtime.enable")
            await asyncio.sleep(1.5)

            # стол с ботами: на экране есть живой интерфейс и идёт игра
            await p.js("document.getElementById('name').value='Клавиши';"
                       "document.getElementById('create').click();")
            await asyncio.sleep(0.8)
            for _ in range(2):
                await p.js("document.getElementById('addbot').click()")
                await asyncio.sleep(0.4)
            await p.js("document.getElementById('start').click()")
            # ждём, пока кончится показ младшего козыря (3 с) и интерфейс успокоится
            await asyncio.sleep(4.2)
            # замораживаем приходящие состояния: дальше интерфейс меняется только от клавиш
            await p.js("ws.onmessage = null; 'заморожено'")
            await asyncio.sleep(0.4)
            await p.js(INSTRUMENT)

            for name, code, vk in FOREIGN_KEYS:
                await p.js("window.__muts = 0; window.__sent.length = 0; 'reset'")
                await p.key(name, code, vk)
                await asyncio.sleep(0.45)
                muts = await p.js("window.__muts")
                sent = await p.js("JSON.stringify(window.__sent)")
                ok = (muts == 0 and sent == "[]")
                print(f"{'ok  ' if ok else 'FAIL'} {name!r:14} изменений в интерфейсе: {muts}, "
                      f"сообщений на сервер: {sent}")
                if not ok:
                    failures.append(name)

            # положительный контроль: игра обязана понимать Escape
            await p.js("document.getElementById('help').classList.remove('hidden'); 'открыли правила'")
            await asyncio.sleep(0.3)
            await p.key("Escape", "Escape", 27)
            await asyncio.sleep(0.4)
            closed = await p.js("document.getElementById('help').classList.contains('hidden')")
            print(f"{'ok  ' if closed else 'FAIL'} Escape закрывает окно правил: {closed}")
            if not closed:
                failures.append("Escape")
    finally:
        if chr_:
            chr_.terminate()
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except Exception:
            srv.kill()

    if failures:
        print(f"\nFAIL: игра реагирует на посторонние клавиши: {failures}")
        return 1
    print("\nPASS: посторонние клавиши (включая PrintScreen) игра игнорирует, Escape работает")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
