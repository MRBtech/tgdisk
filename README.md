# TGDisk

Виртуальный диск на **1 ПБ** в Проводнике Windows, хранящий файлы в приватном канале Telegram.
Сделан на WinFsp + Python (Telethon). Интерфейс на русском, есть консольные команды.

> TGDisk монтирует отдельный виртуальный диск (WinFsp), который показывает размер 1 ПБ и не наследует
> занятое место у диска C:. Файлы физически лежат в локальной папке `TelegramDisk`, а фоновая
> синхронизация загружает их в Telegram и скачивает обратно.

## Возможности

- Виртуальный диск `T:` с меткой **TGDisk** и отображаемым объёмом **1 ПБ** (WinFsp, без драйверов-самоделок).
- Скруглённый тёмный GUI: «Диск», «Синхронизация», «Настройки», вход по QR-коду или номеру телефона.
- Сворачивается в трей; монтирование/размонтирование, смена буквы диска, открытие в Проводнике.
- Синхронизация папки с приватным каналом Telegram: загрузка новых/изменённых файлов, скачивание отсутствующих.
- Большие файлы автоматически режутся на части (лимит Telegram 2 ГБ / 4 ГБ Premium) и склеиваются при скачивании.
- Индекс в SQLite, журнал работы, автосинхронизация по интервалу, автозапуск при входе в Windows.
- Консольные команды `tgdisk` (запуск, журнал, вход, синхронизация, статус и т.д.).
- Запуск на машине без Python — готовый установщик `TGDisk-Setup.exe`.

## Установка

1. Скачайте `TGDisk-Setup.exe` из раздела **Releases** (или соберите сами, см. ниже).
2. Запустите установщик (нужны права администратора — ставится системный драйвер WinFsp).
3. При установке можно создать ярлык на рабочем столе и включить автозапуск.
   Команда `tgdisk` добавляется в `PATH` (папка `bin` установки).

Требования: Windows 10/11 x64, доступ к серверам Telegram (при необходимости — VPN).

## Первый запуск

1. Приложение попросит `api_id` и `api_hash` — бесплатно получаются на <https://my.telegram.org> →
   *API development tools*. Они сохраняются только локально в `%APPDATA%\tgdisk\config.json`.
2. Войдите в Telegram по QR-коду (Настройки → Устройства → Подключить устройство) или по номеру телефона.
3. Приложение создаст приватный канал-хранилище **tgdisk storage**, смонтирует диск `T:` и запустит синхронизацию.
4. Перетаскивайте файлы на диск `T:` — они сохраняются в `%USERPROFILE%\TelegramDisk` и уходят в канал.

## Консольные команды

```text
tgdisk start            запустить приложение (окно/трей), смонтировать диск
tgdisk stop             остановить приложение и размонтировать диск
tgdisk login [--phone]  войти в Telegram (QR или телефон)
tgdisk log [-n N]       журнал работы (--clear — очистить)
tgdisk status [--remote] диск смонтирован? статистика, список файлов в Telegram
tgdisk sync [--dry-run] один проход синхронизации
tgdisk watch [--interval N] [--once]  синхронизация по расписанию в консоли
tgdisk link             создать/проверить канал-хранилище
tgdisk init             пересоздать конфиг
tgdisk --help           справка
```

Журнал: `%APPDATA%\tgdisk\tgdisk.log`. Конфиг и сессия: `%APPDATA%\tgdisk\`.

## Сборка из исходников

Нужны: Python 3.10+ (проверено на 3.14), MSVC (для `passthrough.c`), Inno Setup 6, установленный WinFsp
(для SDK-заголовков `inc`/`lib` и драйвера).

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt pyinstaller
.\.venv\Scripts\python -m unittest discover -s tests -v
```

Сборка файловой системы `tools\passthrough\tgdisk-fs.exe` из `passthrough.c` (пример WinFsp с изменённым
`GetVolumeInfo`, возвращающим 1 ПБ и метку TGDisk):

```bat
call "C:\Program Files\Microsoft Visual Studio\...\vcvars64.bat"
cl /O2 /MT /I "<WinFsp>\inc" passthrough.c /Fe:tgdisk-fs.exe /Fo:passthrough.obj /link /LIBPATH:"<WinFsp>\lib" winfsp-x64.lib advapi32.lib
```

Затем соберите GUI, CLI и установщик одной командой:

```powershell
powershell -ExecutionPolicy Bypass -File installer\build.ps1
```

Результат: `installer\output\TGDisk-Setup.exe`.

Зависимости: `telethon`, `qrcode`, `pillow`, `pystray`; `winfspy` не требуется приложению (используется только для экспериментов).

## Структура

```text
TGDisk.exe / tgdisk.pyw   GUI-приложение (PyInstaller)
tgdisk_cli.py                консольный запуск tgdisk
tgdisk/
  gui.py         интерфейс TGDisk (Tkinter, скруглённые элементы на PIL)
  console.py     консольные команды
  auth.py        вход в Telegram (QR/телефон, 2FA)
  telegram_backend.py  канал, загрузка частями, скачивание
  engine.py      выполнение плана синхронизации
  sync.py        сканирование папки и план
  chunks.py      нарезка/склейка файлов, формат подписи
  index.py       SQLite-индекс версий
  config.py      конфиг, пути, подготовка базы сессии
  session.py     SQLite-сессия Telethon с WAL и немедленным коммитом
tools/passthrough/
  passthrough.c  исходник WinFsp-ФС (GPL-3.0, на основе примера WinFsp)
installer/
  TGDisk.iss  скрипт Inno Setup (GUI, CLI, WinFsp, PATH, автозапуск)
  build.ps1      сборка установщика
  prereq/        winfsp-2.1.25156.msi
```

## Ограничения и предупреждения

- Лимит Telegram — 2 ГБ на файл (4 ГБ у Premium); большие файлы режутся на части (`part_size_mb` в конфиге).
- «Ёмкость» 1 ПБ виртуальная: реальное место ограничено локальным диском и облаком Telegram.
- Данные в облачных чатах Telegram не имеют end-to-end шифрования — не храните здесь секреты.
- Использование Telegram как файлохранилища может противоречить его условиям — для личных бэкпапов риск невелик.
- Удаление файла на диске не удаляет его из Telegram: при следующей синхронизации файл вернётся (защита от случайной потери).
- `tgdisk.session` — фактически ключ от аккаунта; не передавайте его другим.
- На машине с VPN IPv4-серверы Telegram могут быть недоступны — приложение автоматически пробует IPv6.

## Лицензия

GPL-3.0 (см. `LICENSE`): файловая система основана на примере `passthrough.c` из WinFsp (GPLv3).
