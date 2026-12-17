from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

from . import __version__
from .auth import login as run_login
from .config import DEFAULT_CONFIG_PATH, Config, create as create_config
from .engine import SyncEngine
from .index import Index
from .sync import scan_local
from .telegram_backend import TelegramBackend


log = logging.getLogger("tgdisk")


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    _setup_logging(getattr(args, "verbose", False))
    try:
        return _dispatch(args)
    except KeyboardInterrupt:
        print("\nОстановлено.")
        return 130
    except (FileNotFoundError, RuntimeError) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tgdisk",
        description="Синхронизация папки с приватным каналом Telegram",
    )
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH, help="путь к config.json")
    parser.add_argument("-v", "--verbose", action="store_true", help="подробный лог")
    parser.add_argument("--version", action="version", version=f"tgdisk {__version__}")

    sub = parser.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="создать конфиг")
    p_init.add_argument("--api-id", type=int)
    p_init.add_argument("--api-hash")
    p_init.add_argument("--root", type=Path, help="локальная папка для синхронизации")
    p_init.add_argument("--part-size-mb", type=int, default=1900)
    p_init.add_argument("--interval", type=int, default=15, help="интервал автосинхронизации, минут")
    p_init.add_argument("--ipv6", action="store_true", help="подключаться к Telegram по IPv6")

    p_login = sub.add_parser("login", help="войти в Telegram по QR или номеру")
    p_login.add_argument("--phone", action="store_true", help="вход по номеру телефона вместо QR")

    p_link = sub.add_parser("link", help="создать или проверить канал-хранилище")

    p_sync = sub.add_parser("sync", help="один проход синхронизации")
    p_sync.add_argument("--dry-run", action="store_true", help="только показать план")

    p_watch = sub.add_parser("watch", help="синхронизация по расписанию")
    p_watch.add_argument("--interval", type=int, help="интервал в минутах (по умолчанию из конфига)")
    p_watch.add_argument("--once", action="store_true", help="один проход и выход")

    p_status = sub.add_parser("status", help="состояние локальной папки и индекса")
    p_status.add_argument("--remote", action="store_true", help="показать список файлов в Telegram")

    return parser


def _dispatch(args: argparse.Namespace) -> int:
    if args.cmd == "init":
        return _cmd_init(args)
    cfg = Config.load(args.config)
    if args.cmd == "login":
        asyncio.run(run_login(cfg, use_qr=not args.phone))
        return 0
    if args.cmd == "link":
        return asyncio.run(_cmd_link(cfg, args.config))
    if args.cmd == "sync":
        return asyncio.run(_cmd_sync(cfg, args.config, args.dry_run))
    if args.cmd == "watch":
        return asyncio.run(_cmd_watch(cfg, args.config, args))
    if args.cmd == "status":
        return asyncio.run(_cmd_status(cfg, args.config, args.remote))
    raise RuntimeError(f"неизвестная команда: {args.cmd}")


def _cmd_init(args: argparse.Namespace) -> int:
    if args.config.exists():
        answer = input(f"Конфиг уже есть ({args.config}). Перезаписать? [y/N]: ").strip().lower()
        if answer != "y":
            print("Отменено.")
            return 0

    api_id = args.api_id
    if not api_id:
        api_id = int(input("api_id с my.telegram.org: ").strip())
    api_hash = args.api_hash or input("api_hash с my.telegram.org: ").strip()
    if not api_hash:
        raise RuntimeError("api_hash не может быть пустым")

    root = args.root
    if root is None:
        default_root = Path.home() / "TelegramDisk"
        raw = input(f"Локальная папка [{default_root}]: ").strip()
        root = Path(raw) if raw else default_root

    cfg = create_config(
        api_id=api_id,
        api_hash=api_hash,
        root=root,
        part_size_mb=args.part_size_mb,
        interval_minutes=args.interval,
        ipv6=args.ipv6,
    )
    cfg._config_dir = args.config.resolve().parent
    cfg.save(args.config)
    print(f"Конфиг сохранён: {args.config}")
    print(f"Папка синхронизации: {root}")
    print("Дальше: python -m tgdisk login")
    return 0


async def _cmd_link(cfg: Config, config_path: Path) -> int:
    backend = TelegramBackend(cfg, config_path)
    try:
        await backend.ensure_storage()
        channel = cfg.channel
        print(f"Канал-хранилище: «{channel.title}» (id {channel.id})")
        return 0
    finally:
        await backend.close()


async def _cmd_sync(cfg: Config, config_path: Path, dry_run: bool) -> int:
    index = Index(config_path.parent / "index.sqlite")
    backend = TelegramBackend(cfg, config_path)
    try:
        await backend.ensure_storage()
        engine = SyncEngine(cfg.root_path, index, backend, dry_run=dry_run)
        result = await engine.run_once()
        _print_result(result, dry_run)
        return 0 if result.failed == 0 else 2
    finally:
        await backend.close()
        index.close()


async def _cmd_watch(cfg: Config, config_path: Path, args: argparse.Namespace) -> int:
    interval = args.interval or cfg.interval_minutes
    index = Index(config_path.parent / "index.sqlite")
    backend = TelegramBackend(cfg, config_path)
    try:
        await backend.ensure_storage()
        engine = SyncEngine(cfg.root_path, index, backend)
        while True:
            try:
                result = await engine.run_once()
                _print_result(result)
            except Exception as exc:
                log.error("Проход синхронизации не удался: %s", exc)
            if args.once:
                return 0
            print(f"Следующая синхронизация через {interval} мин. Ctrl+C — выход.")
            await asyncio.sleep(interval * 60)
    finally:
        await backend.close()
        index.close()


async def _cmd_status(cfg: Config, config_path: Path, show_remote: bool) -> int:
    root = cfg.root_path
    local = scan_local(root) if root.exists() else {}
    total = sum(f.size for f in local.values())
    index = Index(config_path.parent / "index.sqlite")
    try:
        records = index.all()
    finally:
        index.close()
    print(f"Папка: {root}")
    print(f"Файлов локально: {len(local)} ({_human(total)})")
    print(f"Записей в индексе: {len(records)}")
    print(f"Канал: {'«' + cfg.channel.title + '»' if cfg.channel else 'ещё не создан'}")

    if show_remote:
        backend = TelegramBackend(cfg, config_path)
        try:
            await backend.ensure_storage()
            remote = await backend.list_remote()
            print(f"Файлов в Telegram: {len(remote)}")
            for rf in sorted(remote.values(), key=lambda r: r.path):
                mark = "" if rf.complete else " [неполный]"
                print(f"  {rf.path} — {_human(rf.size)}{mark}")
        finally:
            await backend.close()
    return 0


def _print_result(result, dry_run: bool = False) -> None:
    prefix = "[dry-run] " if dry_run else ""
    print(
        f"{prefix}Загружено: {result.uploaded} ({_human(result.uploaded_bytes)}), "
        f"скачано: {result.downloaded} ({_human(result.downloaded_bytes)}), "
        f"пропущено: {result.adopted}, ошибок: {result.failed}"
    )


def _human(size: int) -> str:
    value = float(size)
    for unit in ("Б", "КБ", "МБ", "ГБ", "ТБ"):
        if value < 1024 or unit == "ТБ":
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} ТБ"


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
    )


if __name__ == "__main__":
    raise SystemExit(main())
