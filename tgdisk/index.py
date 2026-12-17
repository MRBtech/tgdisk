from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass
class FileRecord:
    path: str
    file_id: str
    size: int
    mtime_ns: int
    parts: int
    msg_ids: list[int]


class Index:
    def __init__(self, db_path: Path):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(db_path)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(
            """
            CREATE TABLE IF NOT EXISTS files (
                path TEXT PRIMARY KEY,
                file_id TEXT NOT NULL,
                size INTEGER NOT NULL,
                mtime_ns INTEGER NOT NULL,
                parts INTEGER NOT NULL,
                msg_ids TEXT NOT NULL,
                updated_at REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_files_file_id ON files(file_id);
            """
        )
        self._db.commit()

    def all(self) -> dict[str, FileRecord]:
        rows = self._db.execute("SELECT * FROM files").fetchall()
        return {row["path"]: self._row(row) for row in rows}

    def get(self, path: str) -> FileRecord | None:
        row = self._db.execute("SELECT * FROM files WHERE path = ?", (path,)).fetchone()
        return self._row(row) if row else None

    def by_file_id(self) -> dict[str, FileRecord]:
        rows = self._db.execute("SELECT * FROM files").fetchall()
        return {row["file_id"]: self._row(row) for row in rows}

    def upsert(self, record: FileRecord) -> None:
        self._db.execute(
            """
            INSERT INTO files (path, file_id, size, mtime_ns, parts, msg_ids, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(path) DO UPDATE SET
                file_id = excluded.file_id,
                size = excluded.size,
                mtime_ns = excluded.mtime_ns,
                parts = excluded.parts,
                msg_ids = excluded.msg_ids,
                updated_at = excluded.updated_at
            """,
            (
                record.path,
                record.file_id,
                record.size,
                record.mtime_ns,
                record.parts,
                json.dumps(record.msg_ids),
                time.time(),
            ),
        )
        self._db.commit()

    def remove(self, path: str) -> None:
        self._db.execute("DELETE FROM files WHERE path = ?", (path,))
        self._db.commit()

    def close(self) -> None:
        self._db.close()

    @staticmethod
    def _row(row: sqlite3.Row) -> FileRecord:
        return FileRecord(
            path=row["path"],
            file_id=row["file_id"],
            size=row["size"],
            mtime_ns=row["mtime_ns"],
            parts=row["parts"],
            msg_ids=list(json.loads(row["msg_ids"])),
        )
