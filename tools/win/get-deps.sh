#!/bin/bash
# Подготовка зависимостей для сборки Windows-пакета «Умный дурак».
#
# Скачивает и кэширует в $BUILD (по умолчанию build/win-deps в корне проекта):
#   * официальный embed-Python 3.12 для Windows (python.org);
#   * колёса зависимостей под cp312-win_amd64 — точные версии из
#     tools/win/requirements-win.txt.
#
# Запускается один раз (и повторно после смены версий в requirements-win.txt).
# Уже скачанное не перекачивается. Каждый файл качается curl'ом, поэтому видно
# проценты, объём и скорость; pip используется только как запасной путь.
# Дальше — ./tools/win/build_win.sh.
#
# Переменные:
#   BUILD=/путь   каталог кэша
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
BUILD="${BUILD:-$ROOT/build/win-deps}"

PY_ZIP="$BUILD/python-3.12.10-embed-amd64.zip"
PY_URL="https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip"
WHL_DIR="$BUILD/wheels"
MINGW="${MINGW:-}"
REQ_FILE="$ROOT/tools/win/requirements-win.txt"
UA="Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"

STEP=0
STEPS=3
say() { STEP=$((STEP + 1)); printf '\n== Шаг %d/%d — %s\n' "$STEP" "$STEPS" "$*"; }
die() { printf '\nОШИБКА: %s\n' "$*" >&2; exit 1; }

# fetch <url> <файл>. Без -s: печатается штатный индикатор curl (проценты,
# объём, скорость). Прокси, если он нужен, curl берёт из HTTPS_PROXY/HTTP_PROXY.
fetch() {
  local url="$1" out="$2"
  curl -fL --retry 3 --connect-timeout 15 -A "$UA" -o "$out.part" "$url" || {
    rm -f "$out.part"
    return 1
  }
  mv "$out.part" "$out"
}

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

wheel_name() {  # wheel_name "pydantic-core==2.50.5" → pydantic_core
  printf '%s' "${1%%==*}" | tr 'A-Z' 'a-z' | tr '-' '_'
}

have_wheel() {  # have_wheel "pydantic-core==2.50.5"
  local name ver
  name="$(wheel_name "$1")"
  ver="${1#*==}"
  ls "$WHL_DIR" 2>/dev/null | tr 'A-Z' 'a-z' | grep -q "^${name}-${ver}-"
}

read_reqs() {  # строки вида name==version из requirements-win.txt
  sed 's/#.*//' "$REQ_FILE" | tr -d ' \t\r' | grep -v '^$'
}

# resolve_wheel "click==8.5.1" → две строки: URL и имя файла колеса под Windows.
# JSON-описание версии берём curl'ом (он умеет IPv4/IPv6 и прокси из окружения,
# в отличие от urllib), разбираем питоном.
# Сначала бинарное колесо cp312 win_amd64, потом универсальное -none-any.
resolve_wheel() {
  local spec="$1" json="$BUILD/.pypi.json"
  local name="${spec%%==*}" ver="${spec#*==}"
  rm -f "$json"
  echo "       ищем файл: pypi.org/pypi/${name}/${ver}" >&2
  curl -fsS --max-time 40 --connect-timeout 15 -A "$UA" \
    -o "$json" "https://pypi.org/pypi/${name}/${ver}/json" || return 1
  python3 - "$json" <<'PY'
import json, sys

try:
    with open(sys.argv[1], encoding="utf-8") as f:
        data = json.load(f)
except Exception:
    sys.exit(1)

def rank(fn):
    """Бинарное колесо под Windows предпочтительнее чистого Python."""
    fn = fn.lower()
    if "cp312-cp312-win_amd64.whl" in fn:
        return 0
    if fn.endswith("-none-any.whl"):
        return 1
    return 99

files = [f for f in data.get("urls", []) if f.get("packagetype") == "bdist_wheel"]
files = [f for f in files if rank(f["filename"]) != 99]
if not files:
    sys.exit(1)
best = min(files, key=lambda f: rank(f["filename"]))
print(best["url"])
print(best["filename"])
PY
}

mkdir -p "$BUILD"

# ---- 1. embed-Python -------------------------------------------------------
say "embed-Python 3.12 (Windows x64, ~11 МБ)"
if [ -s "$PY_ZIP" ] && zip_ok "$PY_ZIP"; then
  echo "   уже есть: $PY_ZIP ($(du -h "$PY_ZIP" | cut -f1))"
else
  echo "   $PY_URL"
  fetch "$PY_URL" "$PY_ZIP" || die "не удалось скачать embed-Python.
Скачайте $PY_URL вручную в $PY_ZIP и повторите."
  zip_ok "$PY_ZIP" || die "архив $PY_ZIP повреждён, удалите его и повторите"
  echo "   скачано: $(du -h "$PY_ZIP" | cut -f1)"
fi

# ---- 2. колёса зависимостей ------------------------------------------------
say "колёса зависимостей (cp312 win_amd64)"
[ -f "$REQ_FILE" ] || die "нет $REQ_FILE со списком версий зависимостей."
mkdir -p "$WHL_DIR"
mapfile -t REQS < <(read_reqs)
TOTAL=${#REQS[@]}
missing=()
for pkg in "${REQS[@]}"; do
  have_wheel "$pkg" || missing+=("$pkg")
done
echo "   в списке: $TOTAL, уже есть: $((TOTAL - ${#missing[@]})), скачать: ${#missing[@]}"
if [ ${#missing[@]} -gt 0 ]; then
  if [ -x "$ROOT/.venv/bin/python" ]; then
    PIP_PY="$ROOT/.venv/bin/python"
  else
    PIP_PY="python3"
  fi
  "$PIP_PY" -m pip --version >/dev/null 2>&1 || die "нет pip. Создайте окружение:
  python3 -m venv .venv && ./.venv/bin/python -m pip install -r requirements.txt"
  i=0
  for pkg in "${missing[@]}"; do
    i=$((i + 1))
    echo "   [$i/${#missing[@]}] $pkg"
    if spec="$(resolve_wheel "$pkg")"; then
      url="$(printf '%s\n' "$spec" | sed -n 1p)"
      fn="$(printf '%s\n' "$spec" | sed -n 2p)"
      echo "       качаем: $fn"
      fetch "$url" "$WHL_DIR/$fn" || die "не удалось скачать $fn"
      if ! zip_ok "$WHL_DIR/$fn"; then
        rm -f "$WHL_DIR/$fn"
        die "файл $fn повреждён, повторите запуск"
      fi
    else
      echo "       готового колеса в PyPI нет — качаем через pip"
      "$PIP_PY" -m pip download --no-cache-dir --no-deps --dest "$WHL_DIR" \
        --only-binary=:all: --platform win_amd64 --python-version 3.12 \
        --implementation cp --abi cp312 --progress-bar on --timeout 30 --retries 3 "$pkg" || \
        die "не удалось скачать колесо $pkg (нужен доступ к PyPI)"
    fi
  done
fi
# лишние колёса (от прежних наборов зависимостей) убираем, чтобы кэш
# соответствовал requirements-win.txt
stale=""
for f in "$WHL_DIR"/*.whl; do
  [ -f "$f" ] || continue
  base="$(basename "$f" | tr 'A-Z' 'a-z')"
  keep=0
  for pkg in "${REQS[@]}"; do
    case "$base" in
      "$(wheel_name "$pkg")-${pkg#*==}-"*) keep=1; break ;;
    esac
  done
  [ "$keep" = 1 ] || stale="$stale $base"
done
if [ -n "$stale" ]; then
  echo "   убираю лишние колёса:$stale"
  for name in $stale; do rm -f "$WHL_DIR/$name"; done
fi

bad_whl="$(for f in "$WHL_DIR"/*.whl; do
  case "$f" in
    *none-any.whl|*win_amd64.whl|*win32.whl) ;;
    *) printf '%s\n' "$f" ;;
  esac
done)"
[ -z "$bad_whl" ] || die "в $WHL_DIR есть колёса не под Windows:
$bad_whl"
echo "   готово: $(ls "$WHL_DIR"/*.whl | wc -l) колёс, $(du -sh "$WHL_DIR" | cut -f1)"

# ---- 3. кросс-компилятор: его ставит сборщик, мы только проверяем ----------
say "кросс-компилятор mingw-w64"
if [ -n "$MINGW" ] && [ -x "$MINGW/bin/x86_64-w64-mingw32-gcc-posix" ]; then
  echo "   есть: $MINGW/bin/x86_64-w64-mingw32-gcc-posix"
elif command -v x86_64-w64-mingw32-gcc >/dev/null 2>&1; then
  echo "   есть в системе: $(command -v x86_64-w64-mingw32-gcc)"
else
  echo "   НЕ НАЙДЕН — установите его сами, это требование к машине сборщика:"
  echo "     Debian/Ubuntu: sudo apt install mingw-w64"
  echo "     Fedora:        sudo dnf install mingw64-gcc"
  echo "     Arch:          sudo pacman -S mingw-w64-gcc"
  echo "   или укажите готовый префикс: MINGW=/путь/usr ./tools/win/build_win.sh"
fi

printf '\n== Готово\n'
echo "Кэш: $BUILD"
echo "Дальше: ./tools/win/build_win.sh"
