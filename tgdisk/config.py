from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import asdict, dataclass, field
from pathlib import Path


def prepare_session_db(path: Path) -> None:
    if not path.exists():
        return
    last_error: Exception | None = None
    for _ in range(3):
        try:
            with sqlite3.connect(path, timeout=5) as con:
                con.execute("PRAGMA busy_timeout=5000")
                con.execute("PRAGMA journal_mode=WAL")
            return
        except sqlite3.Error as exc:
            last_error = exc
    raise RuntimeError(f"Не удалось подготовить базу сессии {path}: {last_error}")


def default_config_dir() -> Path:
    base = os.environ.get("APPDATA")
    return Path(base) / "tgdisk" if base else Path.home() / ".tgdisk"


DEFAULT_CONFIG_PATH = default_config_dir() / "config.json"


@dataclass
class ChannelRef:
    id: int
    access_hash: int
    title: str = ""


@dataclass
class Config:
    api_id: int
    api_hash: str
    root: str
    session: str = "tgdisk.session"
    channel: ChannelRef | None = None
    part_size_mb: int = 1900
    interval_minutes: int = 15
    ipv6: bool = False
    drive_letter: str = "T:"
    autosync: bool = True
    cache_gb: int = 10
    preload: bool = True

    @property
    def config_dir(self) -> Path:
        return self._config_dir

    @property
    def root_path(self) -> Path:
        return Path(self.root)

    @property
    def session_path(self) -> Path:
        p = Path(self.session)
        return p if p.is_absolute() else self._config_dir / p

    @property
    def part_size(self) -> int:
        return self.part_size_mb * 1024 * 1024

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = asdict(self)
        if self.channel is None:
            data["channel"] = None
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "Config":
        if not path.exists():
            raise FileNotFoundError(
                f"Конфиг не найден: {path}\nСначала выполните: python -m tgdisk init"
            )
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        channel = data.get("channel")
        cfg = cls(
            api_id=int(data["api_id"]),
            api_hash=str(data["api_hash"]),
            root=str(data["root"]),
            session=str(data.get("session", "tgdisk.session")),
            channel=ChannelRef(**channel) if channel else None,
            part_size_mb=int(data.get("part_size_mb", 1900)),
            interval_minutes=int(data.get("interval_minutes", 15)),
            ipv6=bool(data.get("ipv6", False)),
            drive_letter=str(data.get("drive_letter", "T:")),
            autosync=bool(data.get("autosync", True)),
            cache_gb=int(data.get("cache_gb", 10)),
            preload=bool(data.get("preload", True)),
        )
        cfg._config_dir = path.resolve().parent
        return cfg


def create(
    api_id: int,
    api_hash: str,
    root: Path,
    part_size_mb: int = 1900,
    interval_minutes: int = 15,
    ipv6: bool = False,
) -> Config:
    cfg = Config(
        api_id=api_id,
        api_hash=api_hash,
        root=str(root),
        part_size_mb=part_size_mb,
        interval_minutes=interval_minutes,
        ipv6=ipv6,
    )
    cfg._config_dir = DEFAULT_CONFIG_PATH.parent
    root.mkdir(parents=True, exist_ok=True)
    return cfg
