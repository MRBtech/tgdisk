from __future__ import annotations

import logging
import os
from pathlib import Path

from .backend import Backend
from .index import FileRecord, Index
from .models import Plan, SyncResult, UploadTask, DownloadTask
from .sync import build_plan, scan_local


log = logging.getLogger("tgdisk")


class SyncEngine:
    def __init__(
        self,
        root: Path,
        index: Index,
        backend: Backend,
        dry_run: bool = False,
    ):
        self.root = root.resolve()
        self.index = index
        self.backend = backend
        self.dry_run = dry_run

    async def run_once(self) -> SyncResult:
        local = scan_local(self.root)
        records = self.index.all()
        remote = await self.backend.list_remote()
        plan = build_plan(local, records, remote)
        self._report(plan)

        result = SyncResult(adopted=len(plan.adopted))
        if self.dry_run:
            return result

        remote_by_path = {rf.path: rf for rf in remote.values() if rf.complete}
        for rel in plan.adopted:
            lf = local[rel]
            rf = remote_by_path[rel]
            self.index.upsert(
                FileRecord(
                    path=rel,
                    file_id=rf.file_id,
                    size=lf.size,
                    mtime_ns=lf.mtime_ns,
                    parts=rf.part_count,
                    msg_ids=list(rf.msg_ids),
                )
            )
            log.info("Уже есть в Telegram: %s", rel)

        for task in plan.uploads:
            if await self._upload(task, result):
                result.uploaded += 1
                result.uploaded_bytes += task.file.size
            else:
                result.failed += 1

        for task in plan.downloads:
            if await self._download(task, result):
                result.downloaded += 1
                result.downloaded_bytes += task.remote.size
            else:
                result.failed += 1

        return result

    async def _upload(self, task: UploadTask, result: SyncResult) -> bool:
        rel = task.file.rel_path
        try:
            msg_ids = await self.backend.upload(rel, task.file.abs_path, task.file_id)
        except Exception as exc:
            log.error("Не удалось загрузить %s: %s", rel, exc)
            return False
        self.index.upsert(
            FileRecord(
                path=rel,
                file_id=task.file_id,
                size=task.file.size,
                mtime_ns=task.file.mtime_ns,
                parts=len(msg_ids),
                msg_ids=list(msg_ids),
            )
        )
        if task.replace_msg_ids:
            try:
                await self.backend.delete(task.replace_msg_ids)
            except Exception as exc:
                log.warning("Не удалось удалить старую версию %s: %s", rel, exc)
        log.info("Загружено: %s (%s)", rel, _human(task.file.size))
        return True

    async def _download(self, task: DownloadTask, result: SyncResult) -> bool:
        remote = task.remote
        try:
            dest = self._safe_dest(remote.path)
        except ValueError:
            log.error("Небезопасный путь в Telegram, пропускаю: %r", remote.path)
            return False
        tmp = dest.with_name(dest.name + ".tgdisk-download")
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            await self.backend.download(remote, tmp)
            os.replace(tmp, dest)
            st = dest.stat()
            self.index.upsert(
                FileRecord(
                    path=remote.path,
                    file_id=remote.file_id,
                    size=st.st_size,
                    mtime_ns=st.st_mtime_ns,
                    parts=remote.part_count,
                    msg_ids=list(remote.msg_ids),
                )
            )
        except Exception as exc:
            log.error("Не удалось скачать %s: %s", remote.path, exc)
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            return False
        log.info("Скачано: %s (%s)", remote.path, _human(remote.size))
        return True

    def _safe_dest(self, rel_path: str) -> Path:
        if not rel_path or rel_path.startswith("/") or "\\" in rel_path or ".." in rel_path.split("/"):
            raise ValueError(rel_path)
        dest = (self.root / rel_path).resolve()
        if dest == self.root or self.root not in dest.parents:
            raise ValueError(rel_path)
        return dest

    def _report(self, plan: Plan) -> None:
        log.info(
            "План: загрузить %d, скачать %d, уже синхронизировано %d",
            len(plan.uploads),
            len(plan.downloads),
            len(plan.adopted),
        )
        for warning in plan.warnings:
            log.warning(warning)
        if self.dry_run:
            for task in plan.uploads:
                log.info("[dry-run] upload %s (%s)", task.file.rel_path, _human(task.file.size))
            for task in plan.downloads:
                log.info("[dry-run] download %s (%s)", task.remote.path, _human(task.remote.size))


def _human(size: int) -> str:
    value = float(size)
    for unit in ("Б", "КБ", "МБ", "ГБ", "ТБ"):
        if value < 1024 or unit == "ТБ":
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} ТБ"
