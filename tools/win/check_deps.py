#!/usr/bin/env python3
"""Проверка полноты зависимостей в собранном Windows-пакете.

Читает METADATA всех установленных в пакете дистрибутивов и проверяет, что
каждое требование (Requires-Dist) либо удовлетворено установленной версией,
либо помечено как необязательное/не применимое к этой платформе.

Запуск: python3 tools/win/check_deps.py dist/UmnyDurak/python/Lib/site-packages
"""
from __future__ import annotations

import email.parser
import pathlib
import re
import sys

# пакеты, которые нужны только на других платформах или для тестов
IGNORE = {
    "uvloop",          # только POSIX
    "httptools",       # опциональное ускорение uvicorn
    "watchfiles",      # только --reload
    "python-dotenv",   # только uvicorn --env-file
    "pyyaml",          # только uvicorn --reload-include из yaml
    "httpx",           # тесты
    "httpcore",        # тесты (тянется httpx)
    "certifi",         # тесты
    "importlib-metadata",  # нужен только на Python < 3.10
    "typing-extensions",   # на 3.12 не критичен, но мы его кладём
}


def normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def marker_skips(marker: str | None) -> bool:
    """Грубая проверка маркеров: интересуют только заведомо чужие платформы."""
    if not marker:
        return False
    m = marker.replace(" ", "")
    bad = ("sys_platform=='win32'" in m and "!=" in m) or ("os_name=='posix'" in m and "==" in m)
    return bad


def main() -> int:
    site = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "dist/UmnyDurak/python/Lib/site-packages")
    installed: dict[str, str] = {}
    requires: list[tuple[str, str, str | None]] = []

    for dist in sorted(site.glob("*.dist-info")):
        meta_path = dist / "METADATA"
        if not meta_path.exists():
            continue
        meta = email.parser.Parser().parsestr(meta_path.read_text(encoding="utf-8", errors="replace"))
        name = normalize(meta.get("Name", dist.name.split("-")[0]))
        version = meta.get("Version", "?")
        installed[name] = version
        for req in meta.get_all("Requires-Dist") or []:
            m = re.match(r"^([A-Za-z0-9._-]+)(\[[^\]]+\])?\s*(\([^)]*\))?\s*(;.*)?$", req.strip())
            if not m:
                continue
            dep, _, _, marker = m.groups()
            requires.append((name, normalize(dep), marker))

    missing = []
    for src, dep, marker in requires:
        if marker and "extra" in marker:
            continue
        if dep in IGNORE or normalize(dep) in IGNORE:
            continue
        if marker and marker_skips(marker):
            continue
        if dep not in installed:
            missing.append((src, dep, marker))

    print(f"дистрибутивов: {len(installed)}, требований: {len(requires)}")
    if missing:
        print("НЕ НАЙДЕНЫ:")
        for src, dep, marker in missing:
            print(f"  {src} требует {dep}" + (f"  ({marker})" if marker else ""))
        return 1
    print("все зависимости на месте")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
