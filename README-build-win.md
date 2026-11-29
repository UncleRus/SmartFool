# Сборка пакета для Windows

Инструкция для сборщика. Инструкция для игрока — [`README-win.md`](README-win.md).

Пакет самодостаточный: внутри embed-Python 3.12, все зависимости и игра.
Пользователю не нужен ни Python, ни интернет — распаковал, двойной клик по
`UmnyDurak.exe`, открылся браузер.

Собирается на Linux, без wine: лаунчер компилируется кросс-компилятором
mingw-w64, Python берётся официальным embed-дистрибутивом, зависимости —
колёсами под `cp312 win_amd64`.

Сборка идёт в двух шагах, оба — внутри проекта:

| шаг | что делает | куда пишет |
| --- | --- | --- |
| `./tools/win/get-deps.sh` | скачивает embed-Python и колёса (один раз) | `build/win-deps/` |
| `./tools/win/build_win.sh` | собирает пакет, ничего не скачивает | `dist/UmnyDurak/`, `dist/UmnyDurak-win64.zip` |

## Что должно быть на машине сборщика

1. `python3` 3.10+ и `pip` — используются для распаковки архива, зависимостей и
   сборки zip. В проекте уже есть `.venv`, его pip подходит.
2. Кросс-компилятор mingw-w64 в `PATH`:

   ```bash
   sudo apt install mingw-w64        # Debian/Ubuntu
   sudo dnf install mingw64-gcc      # Fedora
   sudo pacman -S mingw-w64-gcc      # Arch
   ```

   Если компилятор стоит в нестандартном месте — указать префикс:
   `MINGW=/путь/usr ./tools/win/build_win.sh` (ожидается
   `$MINGW/bin/x86_64-w64-mingw32-gcc-posix` или
   `$MINGW/bin/x86_64-w64-mingw32-gcc`).
3. Сеть до `python.org` и PyPI — только на шаге `get-deps.sh`.

## Шаг 1. Зависимости

```bash
./tools/win/get-deps.sh
```

Скачивает в `build/win-deps/`:

- `python-3.12.10-embed-amd64.zip` — официальный embed-дистрибутив
  (проверяется на целостность);
- `wheels/` — 19 колёс под `cp312 win_amd64`: `fastapi uvicorn websockets
  starlette pydantic pydantic-core annotated-types annotated-doc
  typing-extensions typing-inspection anyio idna sniffio click h11 colorama
  deprecated wrapt opentelemetry-api`. `uvicorn` — без extra `[standard]`:
  `uvloop`/`httptools` под Windows не нужны.

Уже скачанное не перекачивается, так что скрипт можно запускать повторно.
Каждый файл качается `curl` с индикатором (проценты, объём, скорость), адреса
колёс берутся из JSON API PyPI. Если в вашей сети нужен прокси, он берётся из
обычных переменных окружения `HTTPS_PROXY`/`HTTP_PROXY` — скрипт их не
переопределяет.

Каталог кэша можно перенести: `BUILD=/путь ./tools/win/get-deps.sh`, тогда и
сборке нужно передать тот же `BUILD`.

## Шаг 2. Сборка

```bash
./tools/win/build_win.sh
```

Скрипт сначала проверяет предпосылки и падает с подсказкой, если чего-то нет:
нет embed-Python или колёс — «запустите `./tools/win/get-deps.sh`»; нет
компилятора — команда установки для своей системы. Дальше:

- компилирует `packaging/launcher.c` в `UmnyDurak.exe`;
- распаковывает embed-Python в `python/`;
- пишет `python/python312._pth`;
- распаковывает колёса в `python/Lib/site-packages`;
- кладёт `server/`, `static/`, `main.py`, `RULES.pdf`, `RULES.md`, `LICENSE`,
  «Прочти меня.txt» и «Запустить без exe.cmd»;
- собирает `dist/UmnyDurak-win64.zip` (флаг UTF-8 в именах файлов, иначе
  Проводник Windows показывает «РџСЂРѕС‡С‚Рё РјРµРЅСЏ.txt»).

## Что внутри пакета

```
UmnyDurak/
  UmnyDurak.exe            лаунчер (packaging/launcher.c), 45 КБ
  Запустить без exe.cmd    запасной запуск, показывает ошибки
  Прочти меня.txt          инструкция для игрока (UTF-8 BOM, CRLF)
  RULES.pdf, RULES.md      правила игры
  LICENSE                  MIT
  app/
    main.py                поднимает uvicorn, открывает браузер
    server/                движок, комнаты, AI, безопасность
    static/                html/js/css + SVG-карты
  python/                  embed-Python 3.12 + Lib/site-packages
    python312._pth         пути: python312.zip, ., Lib\site-packages, ..\app
```

`python312._pth` обязателен: без него embed-Python не видит `site-packages`
и не импортирует `site` (а значит и наши пакеты).

## Проверка зависимостей в собранном пакете

```bash
python3 tools/win/check_deps.py dist/UmnyDurak/python/Lib/site-packages
```

Скрипт читает `METADATA` всех дистрибутивов, сверяет каждое `Requires-Dist` с
установленными версиями и печатает «все зависимости на месте» либо список
недостающих.

## Проверка на Windows

Тестировалось на Windows 10 22H2 (VirtualBox): распаковка, запуск exe,
открытие браузера, `/api/health`, SVG-карты, полная партия с ботом.

Ручная проверка без exe (из папки игры):

```
python\python.exe app\main.py
```

Launcher ищет рядом с собой `python\python.exe` и `app\main.py`; если папка
распакована не полностью — печатает понятную ошибку и ждёт Enter.

## Если не собирается

| сообщение | что делать |
| --- | --- |
| `нет embed-Python` | `./tools/win/get-deps.sh` |
| `в build/win-deps/wheels не хватает колёс` | `./tools/win/get-deps.sh` |
| `нет кросс-компилятора mingw-w64` | поставить пакет из списка выше или задать `MINGW` |
| `не удалось скачать колесо …` | проверить сеть (или задать `HTTPS_PROXY`), повторить `get-deps.sh` |
| `в … есть колёса не под Windows` | удалить из `wheels/` лишние файлы, повторить |
