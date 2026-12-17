from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tgdisk.backend import FakeBackend
from tgdisk.engine import SyncEngine
from tgdisk.index import Index
from tgdisk.sync import file_id_for_version


class EngineTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.root = self.base / "root"
        self.root.mkdir()
        self.index_path = self.base / "index.sqlite"
        self.index = Index(self.index_path)
        self.backend = FakeBackend(part_size=4)

    def tearDown(self):
        self.index.close()
        self._tmp.cleanup()

    def engine(self) -> SyncEngine:
        return SyncEngine(self.root, self.index, self.backend)

    async def test_upload_and_idempotent_second_run(self):
        (self.root / "docs").mkdir()
        payload = "0123456789".encode()
        source = self.root / "docs" / "привет.txt"
        source.write_bytes(payload)

        result = await self.engine().run_once()
        self.assertEqual(result.uploaded, 1)
        self.assertEqual(result.failed, 0)

        remote = await self.backend.list_remote()
        self.assertEqual(len(remote), 1)
        rf = next(iter(remote.values()))
        self.assertEqual(rf.path, "docs/привет.txt")
        self.assertEqual(rf.part_count, 3)
        self.assertTrue(rf.complete)
        stored = self.backend.store[rf.file_id]["parts"]
        self.assertEqual(b"".join(stored), payload)

        second = await self.engine().run_once()
        self.assertEqual(second.uploaded, 0)
        self.assertEqual(second.downloaded, 0)
        self.assertEqual(second.adopted, 0)

    async def test_adopts_files_after_index_loss(self):
        source = self.root / "a.bin"
        source.write_bytes(b"abcdefgh")
        await self.engine().run_once()

        self.index.close()
        self.index_path.unlink()
        self.index = Index(self.index_path)

        result = await self.engine().run_once()
        self.assertEqual(result.adopted, 1)
        self.assertEqual(self.backend.uploads, 1)

    async def test_modified_file_replaces_remote_version(self):
        source = self.root / "a.txt"
        source.write_bytes(b"aaaa")
        await self.engine().run_once()
        old_ids = set(self.backend.deleted)

        source.write_bytes(b"bbbbbbbb")
        result = await self.engine().run_once()
        self.assertEqual(result.uploaded, 1)
        self.assertGreater(len(self.backend.deleted), len(old_ids))
        self.assertEqual(len(self.backend.store), 1)

    async def test_downloads_remote_only_file(self):
        data = b"remote payload"
        file_id = file_id_for_version("from-other.txt", len(data), 1)
        self.backend.put_remote("from-other.txt", data, file_id)

        result = await self.engine().run_once()
        self.assertEqual(result.downloaded, 1)
        self.assertEqual((self.root / "from-other.txt").read_bytes(), data)

        again = await self.engine().run_once()
        self.assertEqual(again.downloaded, 0)

    async def test_restores_deleted_local_file(self):
        source = self.root / "keep.txt"
        source.write_bytes(b"data")
        await self.engine().run_once()
        source.unlink()

        result = await self.engine().run_once()
        self.assertEqual(result.downloaded, 1)
        self.assertEqual(source.read_bytes(), b"data")

    async def test_rejects_path_traversal(self):
        file_id = file_id_for_version("../evil.txt", 1, 1)
        self.backend.put_remote("../evil.txt", b"x", file_id)

        result = await self.engine().run_once()
        self.assertEqual(result.failed, 1)
        self.assertFalse((self.base / "evil.txt").exists())
        self.assertFalse((self.root.parent / "evil.txt").exists())

    async def test_skips_service_files(self):
        (self.root / "desktop.ini").write_text("x")
        (self.root / "movie.part").write_bytes(b"x")
        result = await self.engine().run_once()
        self.assertEqual(result.uploaded, 0)


if __name__ == "__main__":
    unittest.main()
