from __future__ import annotations

import unittest
from pathlib import Path

from tgdisk.models import LocalFile, RemoteFile
from tgdisk.sync import build_plan, file_id_for_version


def local(rel: str, size: int, mtime: int = 1) -> LocalFile:
    return LocalFile(rel_path=rel, abs_path=Path(rel), size=size, mtime_ns=mtime)


def remote(rel: str, size: int, file_id: str, parts: int = 1) -> RemoteFile:
    return RemoteFile(
        file_id=file_id,
        path=rel,
        size=size,
        part_count=parts,
        msg_ids=tuple(range(1, parts + 1)),
        complete=True,
    )


class PlanTests(unittest.TestCase):
    def test_new_local_file_is_uploaded(self):
        plan = build_plan({"a.txt": local("a.txt", 10)}, {}, {})
        self.assertEqual(len(plan.uploads), 1)
        self.assertEqual(plan.uploads[0].file.rel_path, "a.txt")
        self.assertEqual(plan.downloads, [])

    def test_unchanged_file_is_ignored(self):
        rec = type(
            "Rec",
            (),
            {"path": "a.txt", "file_id": "fid", "size": 10, "mtime_ns": 1, "parts": 1, "msg_ids": [7]},
        )()
        plan = build_plan({"a.txt": local("a.txt", 10, 1)}, {"a.txt": rec}, {"fid": remote("a.txt", 10, "fid")})
        self.assertTrue(plan.empty)

    def test_modified_file_replaces_old_version(self):
        rec = type(
            "Rec",
            (),
            {"path": "a.txt", "file_id": "old", "size": 10, "mtime_ns": 1, "parts": 1, "msg_ids": [7]},
        )()
        plan = build_plan({"a.txt": local("a.txt", 20, 2)}, {"a.txt": rec}, {"old": remote("a.txt", 10, "old")})
        self.assertEqual(len(plan.uploads), 1)
        task = plan.uploads[0]
        self.assertNotEqual(task.file_id, "old")
        self.assertEqual(task.replace_msg_ids, (1,))

    def test_remote_only_file_is_downloaded(self):
        plan = build_plan({}, {}, {"fid": remote("docs/b.pdf", 100, "fid")})
        self.assertEqual(len(plan.downloads), 1)
        self.assertEqual(plan.downloads[0].remote.path, "docs/b.pdf")

    def test_missing_local_file_is_restored(self):
        rec = type(
            "Rec",
            (),
            {"path": "a.txt", "file_id": "fid", "size": 10, "mtime_ns": 1, "parts": 1, "msg_ids": [7]},
        )()
        plan = build_plan({}, {"a.txt": rec}, {"fid": remote("a.txt", 10, "fid")})
        self.assertEqual([t.remote.path for t in plan.downloads], ["a.txt"])
        self.assertEqual(plan.uploads, [])

    def test_same_size_remote_file_is_adopted(self):
        rf = remote("a.txt", 10, "fid")
        plan = build_plan({"a.txt": local("a.txt", 10)}, {}, {"fid": rf})
        self.assertEqual(plan.adopted, ["a.txt"])
        self.assertEqual(plan.uploads, [])
        self.assertEqual(plan.downloads, [])

    def test_remote_changed_size_wins(self):
        rec = type(
            "Rec",
            (),
            {"path": "a.txt", "file_id": "fid", "size": 10, "mtime_ns": 1, "parts": 1, "msg_ids": [7]},
        )()
        plan = build_plan({"a.txt": local("a.txt", 10, 1)}, {"a.txt": rec}, {"fid": remote("a.txt", 99, "fid")})
        self.assertEqual(len(plan.downloads), 1)
        self.assertEqual(plan.uploads, [])

    def test_conflict_prefers_local_and_warns(self):
        rec = type(
            "Rec",
            (),
            {"path": "a.txt", "file_id": "fid", "size": 10, "mtime_ns": 1, "parts": 1, "msg_ids": [7]},
        )()
        plan = build_plan(
            {"a.txt": local("a.txt", 20, 2)},
            {"a.txt": rec},
            {"fid": remote("a.txt", 30, "fid")},
        )
        self.assertEqual(len(plan.uploads), 1)
        self.assertTrue(any("изменён" in w for w in plan.warnings))

    def test_incomplete_remote_file_is_skipped(self):
        rf = RemoteFile("fid", "a.txt", 10, 2, (1,), complete=False)
        plan = build_plan({}, {}, {"fid": rf})
        self.assertEqual(plan.downloads, [])
        self.assertTrue(plan.warnings)

    def test_version_id_changes(self):
        self.assertNotEqual(
            file_id_for_version("a", 1, 1),
            file_id_for_version("a", 1, 2),
        )


if __name__ == "__main__":
    unittest.main()
