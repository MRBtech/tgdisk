from __future__ import annotations

import argparse
import asyncio
import ctypes
import logging
import subprocess
import sys
import time
from pathlib import Path

from . import __version__
from .auth import login as run_login
from .cli import _cmd_init, _cmd_link, _cmd_status, _cmd_sync, _cmd_watch, _print_result, _human
from .config import DEFAULT_CONFIG_PATH, Config

APP_DIR = Path(__file__).resolve().parent.parent
GUI_EXE = APP_DIR / "TGDisk.exe"
FS_IMAGE = "tgdisk-fs.exe"
LOG_PATH = DEFAULT_CONFIG_PATH.parent / "tgdisk.log"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tgdisk",
        description="TGDisk — виртуальный диск на 1 ПБ в Telegram (tgdisk + WinFsp)",
    )
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH, help="путь к config.json")
    parser.add_argument("-v", "--verbose", action="store_true", help="подробный вывод")
    parser.add_argument("--version", action="version", version=f"tgdisk {__version__}")

    sub = parser.add_subparsers(dest="cmd", required=True)

    p_start = sub.add_parser("start", help="запустить приложение и смонтировать диск")
    p_start.add_argument("--minimized", action="store_true", help="запустить в трей (без окна) — необязательно")

    sub.add_parser("stop", help="остановить приложение и размонтировать диск")

    p_init = sub.add_parser("init", help="создать конфиг")
    p_init.add_argument("--api-id", type=int)
    p_init.add_argument("--api-hash")
    p_init.add_argument("--root", type=Path, help="локальная папка для синхронизации")
    p_init.add_argument("--part-size-mb", type=int, default=1900)
    p_init.add_argument("--interval", type=int, default=15, help="интервал автосинхронизации, минут")
    p_init.add_argument("--ipv6", action="store_true", help="подключаться к Telegram по IPv6")

    p_login = sub.add_parser("login", help="войти в Telegram (QR-код или номер телефона)")
    p_login.add_argument("--phone", action="store_true", help="вход по номеру телефона вместо QR")

    sub.add_parser("link", help="создать или проверить канал-хранилище")

    p_sync = sub.add_parser("sync", help="один проход синхронизации")
    p_sync.add_argument("--dry-run", action="store_true", help="только показать план")

    p_watch = sub.add_parser("watch", help="синхронизация по расписанию в консоли")
    p_watch.add_argument("--interval", type=int, help="интервал в минутах (по умолчанию из конфига)")
    p_watch.add_argument("--once", action="store_true", help="один проход и выход")

    p_status = sub.add_parser("status", help="состояние диска, папки, индекса и канала")
    p_status.add_argument("--remote", action="store_true", help="показать список файлов в Telegram")

    p_log = sub.add_parser("log", help="показать журнал работы программы")
    p_log.add_argument("-n", "--lines", type=int, default=30, help="сколько последних строк показать")
    p_log.add_argument("--clear", action="store_true", help="очистить журнал")

    return parser


def _running(name: str) -> bool:
    try:
        res = subprocess.run(["tasklist", "/NH", "/FI", f"IMAGENAME eq {name}"], capture_output=True)
        return name.encode("ascii", "ignore").lower() in res.stdout.lower()
    except Exception:
        return False


def _cmd_start(args: argparse.Namespace) -> int:
    if _running("TGDisk.exe"):
        print("TGDisk уже запущен (окно или трей).")
        return 0
    if not GUI_EXE.exists():
        raise RuntimeError(f"Не найден {GUI_EXE}. Запустите из папки проекта или пересоберите exe.")
    subprocess.Popen([str(GUI_EXE)], cwd=str(APP_DIR), close_fds=True)
    print("TGDisk запущен: приложение откроет окно, смонтирует диск и запустит синхронизацию.")
    return 0


def _cmd_stop(_args: argparse.Namespace) -> int:
    killed = False
    for image in ("TGDisk.exe", FS_IMAGE):
        if _running(image):
            subprocess.run(["taskkill", "/F", "/IM", image], capture_output=True)
            killed = True
    if killed:
        print("TGDisk остановлен, виртуальный диск размонтирован.")
    else:
        print("TGDisk не запущен.")
    return 0


def _cmd_login(cfg: Config, args: argparse.Namespace) -> int:
    asyncio.run(run_login(cfg, use_qr=not args.phone))
    return 0


def _cmd_log(args: argparse.Namespace) -> int:
    if args.clear:
        try:
            LOG_PATH.unlink(missing_ok=True)
        except OSError as exc:
            raise RuntimeError(f"Не удалось очистить журнал: {exc}")
        print(f"Журнал очищен: {LOG_PATH}")
        return 0
    if not LOG_PATH.exists():
        print(f"Журнал пока пуст ({LOG_PATH}).")
        return 0
    try:
        lines = LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        raise RuntimeError(f"Не удалось прочитать журнал: {exc}")
    count = max(1, int(args.lines))
    for line in lines[-count:]:
        print(line)
    return 0


def _dispatch(args: argparse.Namespace) -> int:
    if args.cmd == "start":
        return _cmd_start(args)
    if args.cmd == "stop":
        return _cmd_stop(args)
    if args.cmd == "log":
        return _cmd_log(args)
    if args.cmd == "init":
        return _cmd_init(args)
    cfg = Config.load(args.config)
    if args.cmd == "login":
        return _cmd_login(cfg, args)
    if args.cmd == "link":
        return asyncio.run(_cmd_link(cfg, args.config))
    if args.cmd == "sync":
        return asyncio.run(_cmd_sync(cfg, args.config, args.dry_run))
    if args.cmd == "watch":
        return asyncio.run(_cmd_watch(cfg, args.config, args))
    if args.cmd == "status":
        return _dispatch_status(cfg, args)
    raise RuntimeError(f"неизвестная команда: {args.cmd}")


def _volume_label(letter: str) -> str:
    try:
        k = ctypes.windll.kernel32
        k.GetVolumeInformationW.argtypes = [
            ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_wchar_p, ctypes.c_uint32,
        ]
        k.GetVolumeInformationW.restype = ctypes.c_int
        buf = ctypes.create_unicode_buffer(261)
        ok = k.GetVolumeInformationW(f"{letter[0].upper()}:\\", buf, 261, None, None, None, None, 0)
        return buf.value if ok else ""
    except Exception:
        return ""


def _dispatch_status(cfg: Config, args: argparse.Namespace) -> int:
    label = _volume_label(cfg.drive_letter)
    if label == "TGDisk":
        print(f"Диск {cfg.drive_letter} «TGDisk» смонтирован.")
    else:
        print(f"Диск {cfg.drive_letter} не смонтирован.")
    if _running("TGDisk.exe"):
        print("Приложение: запущено.")
    else:
        print("Приложение: не запущено.")
    return asyncio.run(_cmd_status(cfg, args.config, args.remote))


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if getattr(args, "verbose", False) else logging.WARNING,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
    )
    try:
        return _dispatch(args)
    except KeyboardInterrupt:
        print("\nОстановлено.")
        return 130
    except (FileNotFoundError, RuntimeError) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
