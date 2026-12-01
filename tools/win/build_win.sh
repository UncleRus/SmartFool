#!/bin/bash
# Сборка автономного пакета «Умный дурак» для Windows x64 (кросс-сборка на Linux).
#
# Скрипт НИЧЕГО не скачивает: он собирает пакет из заранее подготовленных
# зависимостей и падает с понятной подсказкой, если чего-то нет.
#
# Что должно быть на машине сборщика:
#   1. python3 (3.10+) и pip — для распаковки архива и сборки zip;
#   2. кросс-компилятор mingw-w64 в PATH (Debian/Ubuntu: sudo apt install mingw-w64;
#      Fedora: sudo dnf install mingw64-gcc; Arch: sudo pacman -S mingw-w64-gcc);
#   3. кэш зависимостей: embed-Python 3.12 и колёса под cp312-win_amd64 —
#      их скачивает ./tools/win/get-deps.sh (один раз, ~30 МБ).
#
# Переменные:
#   BUILD=/путь     каталог кэша (по умолчанию build/win-deps в корне проекта)
#   MINGW=/путь/usr префикс mingw, если компилятор не в PATH
#
# Результат: dist/UmnyDurak/ (папка игры) и dist/UmnyDurak-win64.zip
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
BUILD="${BUILD:-$ROOT/build/win-deps}"
MINGW="${MINGW:-}"
DIST="$ROOT/dist"
APP="$DIST/UmnyDurak"
PYVER="312"  # тег файла: python312._pth

PY_ZIP="$BUILD/python-3.12.10-embed-amd64.zip"
WHL_DIR="$BUILD/wheels"
# Точные версии — tools/win/requirements-win.txt; оттуда же список для проверки.
REQ_FILE="$ROOT/tools/win/requirements-win.txt"

STEP=0
STEPS=11
say() { STEP=$((STEP + 1)); printf '\n== Шаг %d/%d — %s\n' "$STEP" "$STEPS" "$*"; }
die() { printf '\nОШИБКА: %s\n' "$*" >&2; exit 1; }

zip_ok() {
  python3 - "$1" <<'PY'
import sys, zipfile
try:
    with zipfile.ZipFile(sys.argv[1]) as z:
        bad = z.testzip()
except Exception:
    sys.exit(1)
sys.exit(1 if bad else 0)
PY
}

# ---- 0. проверка зависимостей ---------------------------------------------
say "проверка зависимостей"
command -v python3 >/dev/null 2>&1 || die "нет python3 (нужен для распаковки архива и сборки zip)."

[ -s "$PY_ZIP" ] && zip_ok "$PY_ZIP" || die "нет embed-Python: $PY_ZIP
Скачайте его один раз: ./tools/win/get-deps.sh"

[ -f "$REQ_FILE" ] || die "нет $REQ_FILE со списком версий зависимостей."
missing=()
while IFS= read -r pkg; do
  name="$(printf '%s' "${pkg%%==*}" | tr 'A-Z' 'a-z' | tr '-' '_')"
  ver="${pkg#*==}"
  ls "$WHL_DIR" 2>/dev/null | tr 'A-Z' 'a-z' | grep -q "^${name}-${ver}-" || missing+=("$pkg")
done < <(sed 's/#.*//' "$REQ_FILE" | tr -d ' \t\r' | grep -v '^$')
[ ${#missing[@]} -eq 0 ] || die "в $WHL_DIR не хватает колёс: ${missing[*]}
Скачайте их один раз: ./tools/win/get-deps.sh"

if [ -n "$MINGW" ] && [ -x "$MINGW/bin/x86_64-w64-mingw32-gcc-posix" ]; then
  GCC="$MINGW/bin/x86_64-w64-mingw32-gcc-posix"
elif command -v x86_64-w64-mingw32-gcc >/dev/null 2>&1; then
  GCC="$(command -v x86_64-w64-mingw32-gcc)"
else
  die "нет кросс-компилятора mingw-w64. Установите его:
  Debian/Ubuntu: sudo apt install mingw-w64
  Fedora:         sudo dnf install mingw64-gcc
  Arch:           sudo pacman -S mingw-w64-gcc
или укажите готовый префикс: MINGW=/путь/usr ./tools/win/build_win.sh"
fi
echo "   python3: $(python3 -V 2>&1)"
echo "   embed-Python: $PY_ZIP"
echo "   колёса: $WHL_DIR (в кэше $(ls "$WHL_DIR"/*.whl | wc -l), нужно $(grep -c '==' "$REQ_FILE"))"
echo "   компилятор: $GCC"

# ---- 1. сборка пакета ------------------------------------------------------
say "подготовка $APP"
rm -rf "$APP" "$DIST/UmnyDurak-win64.zip"
mkdir -p "$APP/app" "$APP/python"

say "launcher.exe (компиляция)"
"$GCC" -O2 -s -static -municode \
    -o "$APP/UmnyDurak.exe" "$ROOT/packaging/launcher.c"

say "embed-Python (распаковка 11 МБ)"
python3 - "$PY_ZIP" "$APP/python" <<'PY'
import sys, zipfile
zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])
PY

say "python312._pth"
cat > "$APP/python/python$PYVER._pth" <<'PTH'
python312.zip
.
Lib\site-packages
..\app
import site
PTH

say "зависимости (распаковка колёс)"
mkdir -p "$APP/python/Lib/site-packages"
# Кладём в пакет ровно то, что перечислено в requirements-win.txt: лишние
# колёса из кэша (например, от прошлых версий зависимостей) не попадают.
python3 - "$WHL_DIR" "$APP/python/Lib/site-packages" "$REQ_FILE" <<'PY'
import sys, zipfile, pathlib
whl_dir, dst, req = (pathlib.Path(a) for a in sys.argv[1:4])
pins = []
for line in req.read_text(encoding="utf-8").splitlines():
    line = line.split("#", 1)[0]
    line = "".join(line.split())
    if "==" not in line:
        continue
    name, ver = line.split("==", 1)
    pins.append((name.lower().replace("-", "_"), ver.strip()))
wheels = []
for name, ver in pins:
    found = sorted(p for p in whl_dir.glob("*.whl")
                   if p.name.lower().startswith(f"{name}-{ver}-"))
    if not found:
        sys.exit(f"нет колеса {name}=={ver} в {whl_dir}")
    wheels.append(found[0])
wheels.sort()
for i, whl in enumerate(wheels, 1):
    print(f"  [{i}/{len(wheels)}] {whl.name}", flush=True)
    with zipfile.ZipFile(whl) as z:
        z.extractall(dst)
PY

say "кодекс правил и лицензия"
cp "$ROOT/static/docs/RULES.pdf" "$APP/RULES.pdf"
cp "$ROOT/RULES.md" "$APP/RULES.md"
cp "$ROOT/LICENSE" "$APP/LICENSE"

say "файлы игры"
cp -a "$ROOT/server" "$APP/app/server"
cp -a "$ROOT/static" "$APP/app/static"
cp "$ROOT/packaging/main.py" "$APP/app/main.py"
find "$APP/app" -name "__pycache__" -type d -prune -exec rm -rf {} +

say "запасной запуск и памятка"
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
APP_VERSION="$(sed -n 's/^APP_VERSION = "\(.*\)"/\1/p' "$ROOT/server/version.py" | head -1)"
APP_VERSION="${APP_VERSION:-1.0.0}"
echo "== Версия: $APP_VERSION"

# README-win.md — markdown-исходник в корне проекта; игроку кладём .txt:
# Блокнот не умеет markdown, поэтому снимаем разметку и подчёркиваем заголовки
python3 - "$ROOT/README-win.md" "$APP/Прочти меня.txt" "$APP_VERSION" <<'PY'
import re, sys, pathlib

src = pathlib.Path(sys.argv[1]).read_text(encoding="utf-8")
out = []
for line in src.splitlines():
    m = re.match(r"^(#{1,6})\s+(.*)$", line)
    if m:
        title = m.group(2)
        out.append(title)
        out.append(("=" if len(m.group(1)) == 1 else "-") * len(title))
        continue
    line = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", line)   # [текст](ссылка)
    line = line.replace("**", "").replace("`", "")
    out.append(line.rstrip())
text = "Умный дурак, версия " + sys.argv[3] + "\n\n" + "\n".join(out).strip() + "\n"
pathlib.Path(sys.argv[2]).write_bytes(b"\xef\xbb\xbf" + text.replace("\n", "\r\n").encode("utf-8"))
PY

say "zip"
# zip собираем через python: он ставит флаг UTF-8 (bit 11) для не-ASCII имён,
# иначе Проводник Windows показывает «РџСЂРѕС‡С‚Рё РјРµРЅСЏ.txt» вместо «Прочти меня.txt»
python3 - "$DIST" <<'PY'
import pathlib, sys, zipfile
root = pathlib.Path(sys.argv[1])
target = root / "UmnyDurak-win64.zip"
target.unlink(missing_ok=True)
base = root / "UmnyDurak"
files = [p for p in sorted(base.rglob("*")) if p.is_file()]
count = 0
with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
    for path in files:
        arc = path.relative_to(root).as_posix()
        info = zipfile.ZipInfo.from_file(path, arc)
        info.compress_type = zipfile.ZIP_DEFLATED
        with open(path, "rb") as src, zf.open(info, "w") as dst:
            dst.write(src.read())
        count += 1
        if count % 100 == 0 or count == len(files):
            print(f"  сжато {count}/{len(files)}", flush=True)
print(f"  файлов в архиве: {count}")
PY

say "размеры"
du -sh "$APP" "$DIST/UmnyDurak-win64.zip"
