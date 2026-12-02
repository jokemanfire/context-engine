import tempfile
import unittest
from pathlib import Path
from unittest import mock

from context_engine.config import Config, EngineConfig, SourceSpec, load_config
from context_engine.engine import ContextEngine
from context_engine.sources.files import FilesSource


def make_engine(docs: Path, cache: Path) -> ContextEngine:
    config = Config(
        name="cache-test",
        sources=[SourceSpec(type="files", path=str(docs), priority=0.8)],
        engine=EngineConfig(cache_path=str(cache)),
    )
    return ContextEngine.from_config(config)


class IndexCacheTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.docs = root / "docs"
        self.docs.mkdir()
        (self.docs / "a.md").write_text("# 部署\n\n先看日志。\n", encoding="utf-8")
        self.cache = root / "cache" / "ctxe.sqlite"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_second_engine_reuses_the_cached_chunks_without_scanning(self):
        first = make_engine(self.docs, self.cache)
        ids = [chunk.id for chunk in first.index()]
        self.assertTrue(self.cache.is_file())

        second = make_engine(self.docs, self.cache)
        with mock.patch.object(FilesSource, "scan", side_effect=AssertionError("scanned")):
            loaded = second.index()
        self.assertEqual([chunk.id for chunk in loaded], ids)
        self.assertEqual(loaded[0].content, "先看日志。")
        self.assertTrue(loaded[0].provenance.path.endswith("a.md"))

    def test_a_changed_file_invalidates_the_cache(self):
        first = make_engine(self.docs, self.cache)
        first.index()
        (self.docs / "a.md").write_text("# 部署\n\n先看日志，再回滚。\n", encoding="utf-8")

        second = make_engine(self.docs, self.cache)
        chunks = second.index()
        self.assertTrue(any("再回滚" in chunk.content for chunk in chunks))

    def test_refresh_persists_the_new_state_for_the_next_process(self):
        engine = make_engine(self.docs, self.cache)
        engine.index()
        (self.docs / "b.md").write_text("# 回滚\n\n上一个镜像。\n", encoding="utf-8")
        engine.refresh(force=True)

        reloaded = make_engine(self.docs, self.cache)
        with mock.patch.object(FilesSource, "scan", side_effect=AssertionError("scanned")):
            chunks = reloaded.index()
        self.assertTrue(any(chunk.provenance.path.endswith("b.md") for chunk in chunks))

    def test_a_corrupt_cache_falls_back_to_a_full_scan(self):
        self.cache.parent.mkdir(parents=True, exist_ok=True)
        self.cache.write_bytes(b"not a sqlite database")
        engine = make_engine(self.docs, self.cache)
        chunks = engine.index()
        self.assertTrue(chunks)
        # A successful scan rewrites the cache, so the next start can reuse it.
        self.assertEqual(self.cache.read_bytes()[:15], b"SQLite format 3")

    def test_no_cache_path_means_no_file(self):
        engine = ContextEngine.from_config(
            Config(name="plain", sources=[SourceSpec(type="files", path=str(self.docs))])
        )
        engine.index()
        self.assertEqual(list(Path(self.tmp.name).glob("*.sqlite")), [])


class CacheConfigTest(unittest.TestCase):
    def test_cache_path_round_trips_through_toml(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "context-engine.toml"
            config = Config(name="c", engine=EngineConfig(cache_path="/tmp/ctxe.sqlite"))
            path.write_text(config.to_toml(), encoding="utf-8")
            loaded = load_config(path)
            self.assertEqual(loaded.engine.cache_path, "/tmp/ctxe.sqlite")


if __name__ == "__main__":
    unittest.main()
