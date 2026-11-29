#!/usr/bin/env bash
# Запуск веб-приложения «Умный дурак».
set -e
cd "$(dirname "$0")"

if [ ! -d .venv ]; then
  echo "Создаю виртуальное окружение .venv …"
  python3 -m venv .venv
fi

./.venv/bin/python -m pip install -q -r requirements.txt

# По умолчанию слушаем только локальный интерфейс: сервер не виден из сети.
# Для игры с других устройств задайте HOST=0.0.0.0 (см. README, «Доступ из сети»).
HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-8000}"
echo "Открой http://localhost:${PORT}  (Ctrl+C для остановки)"
exec ./.venv/bin/python -m uvicorn server.app:app \
  --host "$HOST" --port "$PORT" \
  --ws-max-size 262144 --no-server-header
