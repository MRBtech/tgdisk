from __future__ import annotations

import hashlib
import os
from pathlib import Path

from .chunks import file_id_for
from .models import DownloadTask, LocalFile, Plan, RemoteFile, UploadTask


SKIP_DIRS = {".tgdisk", "$recycle.bin", "system volume information", ".git"}
SKIP_FILES = {"desktop.ini", "thumbs.db", ".ds_store"}
SKIP_SUFFIXES = (".part", ".crdownload", ".tgdisk-download", ".tmp", ".~tmp")
SKIP_PREFIXES = ("~$", ".~")


def file_id_for_version(rel_path: str, size: int, mtime_ns: int) -> str:
    return file_id_for(f"{rel_path}|{size}|{mtime_ns}")


def scan_local(root: Path) -> dict[str, LocalFile]:
    result: dict[str, LocalFile] = {}
    root = root.resolve()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            d
            for d in dirnames
            if d.lower() not in SKIP_DIRS and not os.path.islink(os.path.join(dirpath, d))
        )
        for name in filenames:
            lower = name.lower()
            if lower in SKIP_FILES or lower.endswith(SKIP_SUFFIXES) or lower.startswith(SKIP_PREFIXES):
                continue
            abs_path = Path(dirpath) / name
            if abs_path.is_symlink():
                continue
            try:
                st = abs_path.stat()
            except OSError:
                continue
            if not abs_path.is_file():
                continue
            rel = abs_path.relative_to(root).as_posix()
            result[rel] = LocalFile(
                rel_path=rel,
                abs_path=abs_path,
                size=st.st_size,
                mtime_ns=st.st_mtime_ns,
            )
    return result


def build_plan(
    local: dict[str, LocalFile],
    records: dict[str, "object"],
    remote: dict[str, RemoteFile],
) -> Plan:
    plan = Plan()
    remote_by_path = {rf.path: rf for rf in remote.values() if rf.complete}

    for rel in sorted(local):
        lf = local[rel]
        rec = records.get(rel)
        if rec is None:
            rf = remote_by_path.get(rel)
            if rf is not None and rf.size == lf.size:
                plan.adopted.append(rel)
                continue
            plan.uploads.append(
                UploadTask(
                    file=lf,
                    file_id=file_id_for_version(rel, lf.size, lf.mtime_ns),
                    replace_msg_ids=rf.msg_ids if rf else (),
                )
            )
            continue

        rf = remote.get(rec.file_id)
        local_changed = lf.size != rec.size or lf.mtime_ns != rec.mtime_ns
        remote_missing = rf is None or not rf.complete
        remote_changed = not remote_missing and rf.size != rec.size

        if local_changed:
            if remote_changed:
                plan.warnings.append(
                    f"{rel}: файл изменён и локально, и в Telegram — побеждает локальная версия"
                )
            plan.uploads.append(
                UploadTask(
                    file=lf,
                    file_id=file_id_for_version(rel, lf.size, lf.mtime_ns),
                    replace_msg_ids=rf.msg_ids if rf else (),
                )
            )
        elif remote_missing:
            plan.uploads.append(UploadTask(file=lf, file_id=rec.file_id))
        elif remote_changed:
            plan.warnings.append(f"{rel}: версия в Telegram отличается — скачиваю её")
            plan.downloads.append(DownloadTask(remote=rf))

    for file_id, rf in remote.items():
        if not rf.complete:
            plan.warnings.append(f"{rf.path}: в Telegram не хватает частей, файл пропущен")
            continue
        if rf.path in local:
            continue
        rec = records.get(rf.path)
        if rec is not None and rec.file_id != file_id:
            continue
        plan.downloads.append(DownloadTask(remote=rf))

    return plan


def content_hash(path: Path, limit: int = 4 * 1024 * 1024) -> str:
    digest = hashlib.sha1()
    with path.open("rb") as fh:
        remaining = limit
        while remaining > 0:
            block = fh.read(min(65536, remaining))
            if not block:
                break
            digest.update(block)
            remaining -= len(block)
    return digest.hexdigest()
