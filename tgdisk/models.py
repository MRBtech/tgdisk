from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class LocalFile:
    rel_path: str
    abs_path: Path
    size: int
    mtime_ns: int


@dataclass(frozen=True)
class RemoteFile:
    file_id: str
    path: str
    size: int
    part_count: int
    msg_ids: tuple[int, ...]
    complete: bool = True


@dataclass(frozen=True)
class UploadTask:
    file: LocalFile
    file_id: str
    replace_msg_ids: tuple[int, ...] = ()


@dataclass(frozen=True)
class DownloadTask:
    remote: RemoteFile


@dataclass
class Plan:
    uploads: list[UploadTask] = field(default_factory=list)
    downloads: list[DownloadTask] = field(default_factory=list)
    adopted: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not self.uploads and not self.downloads and not self.adopted


@dataclass
class SyncResult:
    uploaded: int = 0
    downloaded: int = 0
    adopted: int = 0
    failed: int = 0
    uploaded_bytes: int = 0
    downloaded_bytes: int = 0
