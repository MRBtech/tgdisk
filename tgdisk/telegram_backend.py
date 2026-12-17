from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Sequence

from telethon import TelegramClient
from telethon.tl.functions.channels import CreateChannelRequest
from telethon.tl.types import DocumentAttributeFilename, InputPeerChannel, PeerChannel

from .chunks import PartMeta, SliceReader, part_file_name, split_count
from .config import ChannelRef, Config, prepare_session_db
from .models import RemoteFile
from .session import BusySQLiteSession


log = logging.getLogger("tgdisk")


class NotAuthorized(RuntimeError):
    pass


class TelegramBackend:
    def __init__(self, cfg: Config, config_path: Path | None = None):
        self.cfg = cfg
        self.config_path = config_path
        self._use_ipv6 = cfg.ipv6
        self._make_client()
        self._entity = None

    def _make_client(self) -> None:
        prepare_session_db(self.cfg.session_path)
        self.client = TelegramClient(
            BusySQLiteSession(str(self.cfg.session_path)),
            self.cfg.api_id,
            self.cfg.api_hash,
            device_model="tgdisk",
            system_version="Windows",
            use_ipv6=self._use_ipv6,
        )

    async def connect(self) -> None:
        if self.client.is_connected():
            return
        try:
            await self.client.connect()
        except (ConnectionError, OSError, asyncio.TimeoutError) as exc:
            if self._use_ipv6:
                raise
            log.warning("Не удалось подключиться по IPv4 (%s), пробую IPv6", exc)
            self._use_ipv6 = True
            self._make_client()
            await self.client.connect()

    async def ensure_storage(self) -> None:
        await self.connect()
        if not await self.client.is_user_authorized():
            raise NotAuthorized("Нет входа в Telegram. Выполните: python -m tgdisk login")

        if self.cfg.channel is not None:
            try:
                self._entity = InputPeerChannel(
                    channel_id=self.cfg.channel.id,
                    access_hash=self.cfg.channel.access_hash,
                )
                await self.client.get_entity(self._entity)
                return
            except Exception as exc:
                log.warning("Канал из конфига недоступен (%s), создаю новый", exc)

        result = await self.client(
            CreateChannelRequest(
                title="tgdisk storage",
                about="Хранилище tgdisk. Не удаляйте этот канал вручную.",
                megagroup=False,
            )
        )
        channel = result.chats[0]
        self.cfg.channel = ChannelRef(
            id=channel.id,
            access_hash=channel.access_hash,
            title=channel.title,
        )
        if self.config_path is not None:
            self.cfg.save(self.config_path)
        self._entity = InputPeerChannel(
            channel_id=channel.id,
            access_hash=channel.access_hash,
        )
        log.info("Создан приватный канал «%s» (id %s)", channel.title, channel.id)

    async def list_remote(self) -> dict[str, RemoteFile]:
        self._require_entity()
        parts: dict[str, dict[int, int]] = {}
        metas: dict[str, PartMeta] = {}

        async for msg in self.client.iter_messages(self._entity, limit=None):
            meta = PartMeta.parse(getattr(msg, "message", None))
            if meta is None:
                continue
            parts.setdefault(meta.file_id, {})[meta.part] = msg.id
            metas.setdefault(meta.file_id, meta)

        result: dict[str, RemoteFile] = {}
        for file_id, meta in metas.items():
            found = parts[file_id]
            complete = len(found) == meta.total and all(
                n in found for n in range(1, meta.total + 1)
            )
            msg_ids = tuple(found[n] for n in sorted(found))
            result[file_id] = RemoteFile(
                file_id=file_id,
                path=meta.rel_path,
                size=meta.size,
                part_count=meta.total,
                msg_ids=msg_ids,
                complete=complete,
            )
        return result

    async def upload(self, rel_path: str, abs_path: Path, file_id: str) -> tuple[int, ...]:
        self._require_entity()
        size = abs_path.stat().st_size
        total = split_count(size, self.cfg.part_size)
        msg_ids: list[int] = []

        if size == 0:
            meta = PartMeta(file_id=file_id, part=1, total=1, size=0, rel_path=rel_path)
            msg = await self.client.send_message(self._entity, meta.caption())
            return (msg.id,)

        with abs_path.open("rb") as fh:
            for part in range(1, total + 1):
                offset = (part - 1) * self.cfg.part_size
                length = min(self.cfg.part_size, size - offset)
                name = part_file_name(rel_path, part, total)
                reader = SliceReader(fh, offset, length, name)
                meta = PartMeta(
                    file_id=file_id,
                    part=part,
                    total=total,
                    size=size,
                    rel_path=rel_path,
                )
                msg = await self.client.send_file(
                    self._entity,
                    reader,
                    caption=meta.caption(),
                    force_document=True,
                    attributes=[DocumentAttributeFilename(name)],
                    file_size=length,
                )
                msg_ids.append(msg.id)
                log.info("  часть %d/%d: %s", part, total, rel_path)
        return tuple(msg_ids)

    async def download(self, remote: RemoteFile, dest: Path) -> None:
        self._require_entity()
        messages = await self.client.get_messages(self._entity, ids=list(remote.msg_ids))
        if not messages or any(m is None for m in messages):
            raise RuntimeError(f"части файла не найдены в Telegram: {remote.path}")
        by_id = {msg.id: msg for msg in messages}
        ordered = [by_id[msg_id] for msg_id in remote.msg_ids]

        with dest.open("wb") as out:
            for msg in ordered:
                if msg.media is None:
                    continue
                async for chunk in self.client.iter_download(msg.media, request_size=1024 * 1024):
                    out.write(chunk)
        written = dest.stat().st_size
        if written != remote.size:
            raise RuntimeError(
                f"размер не совпал для {remote.path}: получено {written}, ожидалось {remote.size}"
            )

    async def delete(self, msg_ids: Sequence[int]) -> None:
        self._require_entity()
        if msg_ids:
            await self.client.delete_messages(self._entity, list(msg_ids))

    async def close(self) -> None:
        if self.client.is_connected():
            await self.client.disconnect()

    def _require_entity(self) -> None:
        if self._entity is None:
            raise RuntimeError("Хранилище не инициализировано: вызовите ensure_storage()")
