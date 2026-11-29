# Сборка пакета для Windows

Пакет самодостаточный: внутри embed-Python 3.12, все зависимости и игра.
Пользователю не нужен ни Python, ни интернет — распаковал, двойной клик по
`UmnyDurak.exe`, открылся браузер.

Собирается на Linux, без wine: лаунчер компилируется кросс-компилятором
mingw-w64, Python берётся официальным embed-дистрибутивом, зависимости —
колёсами под `cp312 win_amd64`.

## Что нужно один раз подготовить

```bash
# 1. embed-Python нужной версии
mkdir -p /tmp/opencode/winbuild
curl -A "Mozilla/5.0" -O --output-dir /tmp/opencode/winbuild \
  https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip

# 2. колёса под Windows (версии — как в .venv, иначе поведение может отличаться)
cd /home/rus/work/smart_fool
for pkg in fastapi starlette pydantic pydantic-core annotated-types annotated-doc \
           typing-extensions typing-inspection anyio idna sniffio uvicorn click h11 \
           colorama websockets; do
  ./.venv/bin/python -m pip download --no-cache-dir --no-deps \
    --dest /tmp/opencode/winbuild/wheels --only-binary=:all: \
    --platform win_amd64 --python-version 3.12 --implementation cp --abi cp312 "$pkg"
done

# 3. кросс-компилятор (без установки в систему: распаковываем .deb в /tmp)
mkdir -p /tmp/opencode/mingw && cd /tmp/opencode/mingw
apt-get download gcc-mingw-w64-x86-64-posix binutils-mingw-w64-x86-64 \
  mingw-w64-x86-64-dev mingw-w64-common gcc-mingw-w64-base
for f in *.deb; do dpkg -x "$f" root; done
```

## Сборка

```bash
./tools/win/build_win.sh
```

Результат:

- `dist/UmnyDurak/` — папка игры;
- `dist/UmnyDurak-win64.zip` — то, что отдаётся пользователю (~16 МБ).

## Что внутри пакета

```
UmnyDurak/
  UmnyDurak.exe            лаунчер (packaging/launcher.c), 45 КБ
  Запустить без exe.cmd    запасной запуск, показывает ошибки
  Прочти меня.txt          инструкция для игрока (UTF-8 BOM, CRLF)
  app/
    main.py                поднимает uvicorn, открывает браузер
    server/                движок, комнаты, AI, безопасность
    static/                html/js/css + SVG-карты
  python/                  embed-Python 3.12 + Lib/site-packages
    python312._pth         пути: python312.zip, ., Lib\site-packages, ..\app
```

`python312._pth` обязателен: без него embed-Python не видит `site-packages`
и не импортирует `site` (а значит и наши пакеты).

## Проверка на Windows

Тестировалось на Windows 10 22H2 (VirtualBox): распаковка, запуск exe,
открытие браузера, `/api/health`, SVG-карты, полная партия с ботом.

Ручная проверка без exe (из папки игры):

```
python\python.exe app\main.py
```

Launcher ищет рядом с собой `python\python.exe` и `app\main.py`; если папка
распакована не полностью — печатает понятную ошибку и ждёт Enter.
