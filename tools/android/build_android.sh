#!/usr/bin/env bash
# Сборка Android-приложения «Умный дурак».
#
# Приложение — обёртка: внутрь APK кладутся те же server/ и static/, что и в
# веб-версии, плюс Python-интерпретатор (Chaquopy). Отдельной «мобильной»
# копии игры нет, поэтому правки в игре автоматически попадают в приложение.
#
# Что нужно на машине:
#   * Android SDK с platform-tools, platforms и build-tools (ANDROID_HOME);
#   * JDK 17 или новее (JAVA_HOME);
#   * Gradle wrapper из репозитория (android/gradlew): он сам скачает нужную
#     версию Gradle при первой сборке — системный gradle не нужен;
#   * Python 3.14 на машине сборки — Chaquopy собирает под ту же версию;
#   * сеть: Gradle и Chaquopy скачивают зависимости при первой сборке.
set -euo pipefail

cd "$(dirname "$0")/../.."
ROOT="$(pwd)"
ANDROID_DIR="$ROOT/android"
APP_ASSETS="$ANDROID_DIR/app/src/main/assets/app"
APK_DIR="$ANDROID_DIR/app/build/outputs/apk"
DIST="$ROOT/dist"
BUILD_TYPE="${BUILD_TYPE:-debug}"

step=0
STEPS=5
APP_VERSION="$(sed -n 's/^APP_VERSION = "\(.*\)"/\1/p' "$ROOT/server/version.py" | head -1)"
APP_VERSION="${APP_VERSION:-1.0.0}"

say() { step=$((step + 1)); printf '\n== Шаг %d/%d — %s\n' "$step" "$STEPS" "$*"; }
die() { printf '\nОШИБКА: %s\n' "$*" >&2; exit 1; }

say "проверка инструментов"
[ -d "$ROOT/server" ] || die "нет каталога server/ — запускайте скрипт из репозитория игры"

SDK="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}"
if [ -z "$SDK" ] && [ -f "$ANDROID_DIR/local.properties" ]; then
  SDK="$(sed -n 's/^sdk\.dir=//p' "$ANDROID_DIR/local.properties")"
fi
if [ -z "$SDK" ] && [ -d "$HOME/Android/Sdk" ]; then
  SDK="$HOME/Android/Sdk"
fi
[ -n "$SDK" ] || die "Android SDK не найден: задайте ANDROID_HOME или sdk.dir в android/local.properties"
[ -d "$SDK/platforms" ] || die "в SDK нет platforms/: установите platform-tools, platforms;android-36 и build-tools"
echo "   SDK: $SDK"

if [ -z "${JAVA_HOME:-}" ]; then
  for candidate in /usr/lib/jvm/java-21-openjdk-amd64 /usr/lib/jvm/java-17-openjdk-amd64; do
    [ -x "$candidate/bin/javac" ] && JAVA_HOME="$candidate" && break
  done
fi
[ -n "${JAVA_HOME:-}" ] && [ -x "$JAVA_HOME/bin/javac" ] \
  || die "JDK не найден: задайте JAVA_HOME (нужен JDK 17 или новее)"
echo "   JDK: $JAVA_HOME"

GRADLE_BIN=""
if [ -x "$ANDROID_DIR/gradlew" ]; then
  GRADLE_BIN="$ANDROID_DIR/gradlew"
elif command -v gradle >/dev/null 2>&1; then
  GRADLE_BIN="$(command -v gradle)"
else
  die "Gradle не найден: положите gradlew в android/ или установите gradle"
fi
echo "   Gradle: $GRADLE_BIN"

PY314="$(command -v python3.14 || true)"
[ -n "$PY314" ] || die "нужен python3.14: Chaquopy собирает приложение под ту же версию Python"
echo "   Python для сборки: $PY314"

say "подготовка файлов игры (server/ и static/ → assets)"
rm -rf "$APP_ASSETS"
mkdir -p "$APP_ASSETS"
cp -r "$ROOT/server" "$APP_ASSETS/server"
cp -r "$ROOT/static" "$APP_ASSETS/static"
find "$APP_ASSETS" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true
find "$APP_ASSETS" -name "*.pyc" -delete 2>/dev/null || true
echo "   файлов: $(find "$APP_ASSETS" -type f | wc -l), объём: $(du -sh "$APP_ASSETS" | cut -f1)"

say "сборка APK ($BUILD_TYPE)"
export ANDROID_HOME="$SDK" ANDROID_SDK_ROOT="$SDK" JAVA_HOME
cd "$ANDROID_DIR"
if [ "$BUILD_TYPE" = "release" ]; then
  "$GRADLE_BIN" -PappVersion="$APP_VERSION" assembleRelease
  # подпись отладочным ключом даёт app-release.apk; без неё — unsigned
  APK="$APK_DIR/release/app-release.apk"
else
  "$GRADLE_BIN" -PappVersion="$APP_VERSION" assembleDebug
  APK="$APK_DIR/debug/app-debug.apk"
fi
[ -f "$APK" ] || APK="$APK_DIR/release/app-release-unsigned.apk"
[ -f "$APK" ] || die "APK не появился: $APK"

say "копирование в dist/"
mkdir -p "$DIST"
OUT="$DIST/UmnyDurak-android-$BUILD_TYPE.apk"
cp "$APK" "$OUT"
echo "   $OUT ($(du -h "$OUT" | cut -f1))"

say "готово"
echo "   Установка на подключённое устройство:"
echo "     adb install -r \"$OUT\""
if [ "$BUILD_TYPE" != "release" ]; then
  echo "   Это отладочная сборка: подписана отладочным ключом, для раздачи"
  echo "   нужна release-сборка с собственным ключом (BUILD_TYPE=release)."
fi
