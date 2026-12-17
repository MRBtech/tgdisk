from __future__ import annotations

import base64
import hashlib
import math
from dataclasses import dataclass
from typing import BinaryIO


CAPTION_PREFIX = "TGDISK1"
MAX_REMOTE_NAME = 64


def file_id_for(rel_path: str) -> str:
    return hashlib.sha1(rel_path.encode("utf-8")).hexdigest()[:16]


def split_count(size: int, part_size: int) -> int:
    if size <= 0:
        return 1
    return max(1, math.ceil(size / part_size))


def encode_path(rel_path: str) -> str:
    return base64.urlsafe_b64encode(rel_path.encode("utf-8")).decode("ascii").rstrip("=")


def decode_path(token: str) -> str:
    padded = token + "=" * (-len(token) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")


@dataclass(frozen=True)
class PartMeta:
    file_id: str
    part: int
    total: int
    size: int
    rel_path: str

    def caption(self) -> str:
        return "|".join(
            [
                CAPTION_PREFIX,
                self.file_id,
                str(self.part),
                str(self.total),
                str(self.size),
                encode_path(self.rel_path),
            ]
        )

    @classmethod
    def parse(cls, caption: str | None) -> "PartMeta | None":
        if not caption or not caption.startswith(CAPTION_PREFIX + "|"):
            return None
        parts = caption.split("|")
        if len(parts) != 6:
            return None
        try:
            meta = cls(
                file_id=parts[1],
                part=int(parts[2]),
                total=int(parts[3]),
                size=int(parts[4]),
                rel_path=decode_path(parts[5]),
            )
        except (ValueError, UnicodeDecodeError):
            return None
        if meta.total < 1 or not 1 <= meta.part <= meta.total or meta.size < 0:
            return None
        return meta


def part_file_name(rel_path: str, part: int, total: int) -> str:
    name = rel_path.rsplit("/", 1)[-1]
    if total == 1:
        return name[:MAX_REMOTE_NAME]
    if "." in name and not name.startswith("."):
        stem, suffix = name.rsplit(".", 1)
        suffix = "." + suffix[:8]
    else:
        stem, suffix = name, ""
    room = MAX_REMOTE_NAME - len(suffix) - len(f".part{total:03d}")
    stem = stem[: max(1, room)]
    return f"{stem}.part{part:03d}{suffix}"


class SliceReader:
    __slots__ = ("_fh", "_start", "_length", "_pos", "name")

    def __init__(self, fh: BinaryIO, offset: int, length: int, name: str = "part"):
        self._fh = fh
        self._start = offset
        self._length = length
        self._pos = 0
        self.name = name

    def read(self, size: int = -1) -> bytes:
        remaining = self._length - self._pos
        if remaining <= 0:
            return b""
        if size is None or size < 0 or size > remaining:
            size = remaining
        self._fh.seek(self._start + self._pos)
        data = self._fh.read(size)
        self._pos += len(data)
        return data

    def seek(self, pos: int, whence: int = 0) -> int:
        if whence == 0:
            new_pos = pos
        elif whence == 1:
            new_pos = self._pos + pos
        elif whence == 2:
            new_pos = self._length + pos
        else:
            raise ValueError(f"invalid whence: {whence}")
        self._pos = max(0, min(new_pos, self._length))
        return self._pos

    def tell(self) -> int:
        return self._pos

    def seekable(self) -> bool:
        return True

    def readable(self) -> bool:
        return True

    def __len__(self) -> int:
        return self._length

    def __enter__(self) -> "SliceReader":
        return self

    def __exit__(self, *exc_info) -> None:
        return None
