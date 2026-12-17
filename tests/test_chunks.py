from __future__ import annotations

import io
import unittest

from tgdisk.chunks import (
    PartMeta,
    SliceReader,
    file_id_for,
    part_file_name,
    split_count,
)


class CaptionTests(unittest.TestCase):
    def test_roundtrip_with_unicode_and_pipes(self):
        meta = PartMeta(
            file_id="abc123",
            part=2,
            total=5,
            size=10_000,
            rel_path="Фото/отпуск 2026|финал.jpg",
        )
        parsed = PartMeta.parse(meta.caption())
        self.assertEqual(parsed, meta)

    def test_rejects_foreign_caption(self):
        self.assertIsNone(PartMeta.parse("просто текст"))
        self.assertIsNone(PartMeta.parse(None))
        self.assertIsNone(PartMeta.parse("TGDISK1|a|b|1|1|x"))

    def test_rejects_impossible_part_numbers(self):
        bad = "TGDISK1|abc|5|3|100|ZmlsZS50eHQ"
        self.assertIsNone(PartMeta.parse(bad))

    def test_part_names_fit_telegram_limit(self):
        name = part_file_name("очень длинное имя файла " * 5 + ".mkv", 3, 12)
        self.assertLessEqual(len(name), 64)
        self.assertTrue(name.endswith(".mkv"))
        self.assertIn(".part003", name)


class SplitTests(unittest.TestCase):
    def test_counts(self):
        self.assertEqual(split_count(0, 100), 1)
        self.assertEqual(split_count(100, 100), 1)
        self.assertEqual(split_count(101, 100), 2)
        self.assertEqual(split_count(1000, 300), 4)

    def test_file_id_depends_on_version(self):
        a = file_id_for("a.txt|10|1")
        b = file_id_for("a.txt|11|1")
        self.assertNotEqual(a, b)
        self.assertEqual(len(a), 16)


class SliceReaderTests(unittest.TestCase):
    def test_reads_only_its_window(self):
        data = bytes(range(256)) * 4
        with io.BytesIO(data) as fh:
            reader = SliceReader(fh, 100, 50, "x.bin")
            self.assertEqual(reader.read(), data[100:150])
            self.assertEqual(reader.read(), b"")

    def test_seek_and_partial_reads(self):
        data = b"abcdefghij"
        with io.BytesIO(data) as fh:
            reader = SliceReader(fh, 2, 5)
            self.assertEqual(reader.read(2), b"cd")
            reader.seek(0)
            self.assertEqual(reader.read(), b"cdefg")
            reader.seek(-2, 2)
            self.assertEqual(reader.read(), b"fg")
            self.assertEqual(len(reader), 5)


if __name__ == "__main__":
    unittest.main()
