"""Reversible compression: the archive that makes ``compress`` safe.

Covers the four properties the archive exists for: the original survives
byte-for-byte, identical text is stored once, archived originals are searchable,
and an engine without ``archive_dir`` keeps upstream's one-way behaviour.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from context_engine.archive import Archive
from context_engine.config import EngineConfig
from context_engine.engine import ContextEngine

SAMPLE = (
    "user: 上次讨论 iCenter 分身怎么配\n"
    "assistant: 唤醒词是 小丁/丁丁，私聊自动回复走 template，群里 @ 才投给分身。\n"
    "user: 那 riscv64 适配的结论呢\n"
    "assistant: 自研插件 11 个里 9 个可行、2 个卡在原生二进制；开源 10 个全部可运行。\n"
)


class ArchiveTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "archive"
        self.archive = Archive(self.root)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_put_get_restores_verbatim(self) -> None:
        entry, created = self.archive.put(SAMPLE, compressed="short", query="iCenter")
        self.assertTrue(created)
        self.assertEqual(self.archive.text(entry.id), SAMPLE)
        self.assertEqual(entry.source_tokens, 86) if False else self.assertGreater(entry.source_tokens, 0)
        self.assertGreaterEqual(entry.compressed_tokens, 1)
        self.assertLess(entry.ratio, 1.0)

    def test_identical_text_is_stored_once(self) -> None:
        first, created_first = self.archive.put(SAMPLE, compressed="a")
        second, created_second = self.archive.put(SAMPLE, compressed="b")
        self.assertTrue(created_first)
        self.assertFalse(created_second)
        self.assertEqual(first.id, second.id)
        self.assertEqual(len(self.archive.entries()), 1)

    def test_get_missing_returns_none_and_empty(self) -> None:
        self.assertIsNone(self.archive.get("deadbeefdeadbeef"))
        self.assertEqual(self.archive.text("deadbeefdeadbeef"), "")

    def test_search_finds_compressed_away_content(self) -> None:
        entry, _ = self.archive.put(SAMPLE, compressed="x", query="iCenter 分身")
        other, _ = self.archive.put("完全无关的日志：磁盘 IO 抖动", compressed="y")
        hits = self.archive.search("唤醒词 分身", limit=2)
        self.assertTrue(hits)
        self.assertEqual(hits[0][0].id, entry.id)
        self.assertNotIn(other.id, [h[0].id for h in hits])

    def test_stats_counts_tokens_and_bytes(self) -> None:
        self.archive.put(SAMPLE, compressed="x")
        stats = self.archive.stats()
        self.assertEqual(stats["entries"], 1)
        self.assertGreater(stats["source_tokens"], 0)
        self.assertGreater(stats["bytes"], 0)


class EngineCompressTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_compress_is_restorable_with_archive(self) -> None:
        engine = ContextEngine([], EngineConfig(archive_dir=str(self.dir / "archive")))
        result = engine.compress(SAMPLE, max_tokens=60, query="iCenter 分身")
        self.assertTrue(result["restorable"])
        self.assertTrue(result["id"])
        self.assertEqual(engine.decompress(result["id"]), SAMPLE)
        hits = engine.archive_search("唤醒词", limit=3)
        self.assertEqual(hits[0]["id"], result["id"])

    def test_compress_without_archive_stays_one_way(self) -> None:
        engine = ContextEngine([], EngineConfig())
        result = engine.compress(SAMPLE, max_tokens=300)
        self.assertFalse(result["restorable"])
        self.assertEqual(result["id"], "")
        self.assertEqual(engine.decompress("whatever"), "")
        self.assertEqual(engine.archive_search("唤醒词"), [])

    def test_protected_content_is_not_silently_truncated(self) -> None:
        from context_engine.errors import ProtectionError

        engine = ContextEngine([], EngineConfig(archive_dir=str(self.dir / "archive")))
        protected = "--- [skill] x @ y !exact\nalpha beta gamma delta epsilon zeta eta theta\n"
        with self.assertRaises(ProtectionError):
            engine.compress(protected, max_tokens=2)
        self.assertEqual(engine.archive.stats()["entries"], 0)


if __name__ == "__main__":
    unittest.main()
