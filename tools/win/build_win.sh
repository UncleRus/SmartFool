#!/bin/bash
# Сборка автономного пакета «Умный дурак» для Windows x64.
#
# Требуется заранее подготовленное (см. tools/win/README-build.md):
#   /tmp/opencode/winbuild/python-3.12.10-embed-amd64.zip
#   /tmp/opencode/winbuild/wheels/*.whl          (cp312 win_amd64)
#   /tmp/opencode/mingw/root/usr/bin/x86_64-w64-mingw32-gcc-posix
#
# Результат: dist/UmnyDurak/ (папка игры) и dist/UmnyDurak-win64.zip
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
BUILD="${BUILD:-/tmp/opencode/winbuild}"
MINGW="${MINGW:-/tmp/opencode/mingw/root/usr}"
DIST="$ROOT/dist"
APP="$DIST/UmnyDurak"
PYVER="312"  # тег файла: python312._pth

echo "== чистим $APP"
rm -rf "$APP" "$DIST/UmnyDurak-win64.zip"
mkdir -p "$APP/app" "$APP/python"

echo "== launcher.exe"
"$MINGW/bin/x86_64-w64-mingw32-gcc-posix" -O2 -s -static -municode \
    -o "$APP/UmnyDurak.exe" "$ROOT/packaging/launcher.c"

echo "== embed python"
python3 - "$BUILD/python-3.12.10-embed-amd64.zip" "$APP/python" <<'PY'
import sys, zipfile
zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])
PY

echo "== python3xx._pth"
cat > "$APP/python/python$PYVER._pth" <<'PTH'
python312.zip
.
Lib\site-packages
..\app
import site
PTH

echo "== зависимости"
mkdir -p "$APP/python/Lib/site-packages"
python3 - "$BUILD/wheels" "$APP/python/Lib/site-packages" <<'PY'
import sys, zipfile, pathlib
dst = pathlib.Path(sys.argv[2])
for whl in sorted(pathlib.Path(sys.argv[1]).glob("*.whl")):
    with zipfile.ZipFile(whl) as z:
        z.extractall(dst)
    print("  +", whl.name)
PY

echo "== кодекс правил"
cp "$ROOT/static/docs/RULES.pdf" "$APP/RULES.pdf"
cp "$ROOT/RULES.md" "$APP/RULES.md"
cp "$ROOT/LICENSE" "$APP/LICENSE"

echo "== файлы игры"
cp -a "$ROOT/server" "$APP/app/server"
cp -a "$ROOT/static" "$APP/app/static"
cp "$ROOT/packaging/main.py" "$APP/app/main.py"
find "$APP/app" -name "__pycache__" -type d -prune -exec rm -rf {} +

echo "== запасной запуск и памятка"
# .cmd пишем с CRLF: cmd.exe надёжнее работает с виндовыми переводами строк
python3 - "$APP/Запустить без exe.cmd" <<'PY'
import sys, pathlib
text = (
    "@echo off\r\n"
    "chcp 65001 >nul\r\n"
    'cd /d "%~dp0"\r\n'
    '"python\\python.exe" "app\\main.py"\r\n'
    "if errorlevel 1 pause\r\n"
)
pathlib.Path(sys.argv[1]).write_text(text, encoding="utf-8", newline="")
PY
python3 - "$ROOT/packaging/README-win.txt" "$APP/Прочти меня.txt" <<'PY'
import sys, pathlib
pathlib.Path(sys.argv[2]).write_text(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"), encoding="utf-8-sig")
PY

echo "== zip"
# zip собираем через python: он ставит флаг UTF-8 (bit 11) для не-ASCII имён,
# иначе Проводник Windows показывает «РџСЂРѕС‡С‚Рё РјРµРЅСЏ.txt» вместо «Прочти меня.txt»
python3 - "$DIST" <<'PY'
import pathlib, sys, zipfile
root = pathlib.Path(sys.argv[1])
target = root / "UmnyDurak-win64.zip"
target.unlink(missing_ok=True)
base = root / "UmnyDurak"
count = 0
with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
    for path in sorted(base.rglob("*")):
        if path.is_file():
            arc = path.relative_to(root).as_posix()
            info = zipfile.ZipInfo.from_file(path, arc)
            info.compress_type = zipfile.ZIP_DEFLATED
            with open(path, "rb") as src, zf.open(info, "w") as dst:
                dst.write(src.read())
            count += 1
print(f"  файлов в архиве: {count}")
PY

echo "== размеры"
du -sh "$APP" "$DIST/UmnyDurak-win64.zip"
