from __future__ import annotations

import itertools
from pathlib import Path
from typing import Protocol, Sequence

from .models import RemoteFile


class Backend(Protocol):
    async def ensure_storage(self) -> None: ...

    async def list_remote(self) -> dict[str, RemoteFile]: ...

    async def upload(
        self, rel_path: str, abs_path: Path, file_id: str
    ) -> tuple[int, ...]: ...

    async def download(self, remote: RemoteFile, dest: Path) -> None: ...

    async def delete(self, msg_ids: Sequence[int]) -> None: ...

    async def close(self) -> None: ...


class FakeBackend:
    def __init__(self, part_size: int = 1024 * 1024):
        self.part_size = part_size
        self.store: dict[str, dict] = {}
        self.deleted: list[int] = []
        self.uploads = 0
        self.downloads = 0
        self._msg_seq = itertools.count(1)

    def put_remote(self, rel_path: str, data: bytes, file_id: str) -> RemoteFile:
        chunk_count = max(1, -(-len(data) // self.part_size))
        chunks = [data[i * self.part_size : (i + 1) * self.part_size] for i in range(chunk_count)]
        msg_ids = tuple(next(self._msg_seq) for _ in chunks)
        self.store[file_id] = {
            "path": rel_path,
            "size": len(data),
            "parts": chunks,
            "msg_ids": msg_ids,
        }
        return RemoteFile(
            file_id=file_id,
            path=rel_path,
            size=len(data),
            part_count=chunk_count,
            msg_ids=msg_ids,
        )

    async def ensure_storage(self) -> None:
        return None

    async def list_remote(self) -> dict[str, RemoteFile]:
        result: dict[str, RemoteFile] = {}
        for file_id, item in self.store.items():
            result[file_id] = RemoteFile(
                file_id=file_id,
                path=item["path"],
                size=item["size"],
                part_count=len(item["parts"]),
                msg_ids=tuple(item["msg_ids"]),
            )
        return result

    async def upload(self, rel_path: str, abs_path: Path, file_id: str) -> tuple[int, ...]:
        data = abs_path.read_bytes()
        chunk_count = max(1, -(-len(data) // self.part_size))
        chunks = [data[i * self.part_size : (i + 1) * self.part_size] for i in range(chunk_count)]
        msg_ids = tuple(next(self._msg_seq) for _ in chunks)
        self.store[file_id] = {
            "path": rel_path,
            "size": len(data),
            "parts": chunks,
            "msg_ids": msg_ids,
        }
        self.uploads += 1
        return msg_ids

    async def download(self, remote: RemoteFile, dest: Path) -> None:
        item = self.store.get(remote.file_id)
        if item is None:
            raise FileNotFoundError(remote.file_id)
        dest.write_bytes(b"".join(item["parts"]))
        self.downloads += 1

    async def delete(self, msg_ids: Sequence[int]) -> None:
        self.deleted.extend(msg_ids)
        gone = set(msg_ids)
        empty: list[str] = []
        for file_id, item in self.store.items():
            item["msg_ids"] = tuple(m for m in item["msg_ids"] if m not in gone)
            if not item["msg_ids"]:
                empty.append(file_id)
        for file_id in empty:
            del self.store[file_id]

    async def close(self) -> None:
        return None
