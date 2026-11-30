import json
import tempfile
import unittest
from pathlib import Path

from context_engine.config import Config, EngineConfig, SourceSpec
from context_engine.engine import ContextEngine
from context_engine.ir import Kind


def turn(role, content, ts):
    return json.dumps({"role": role, "content": content, "timestamp": ts}, ensure_ascii=False) + "\n"


class DynamicIndexTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "memory").mkdir()
        (self.root / "sessions").mkdir()
        (self.root / "docs").mkdir()
        (self.root / "memory" / "MEMORY.md").write_text("# M\n\n## work\n- alpha\n", encoding="utf-8")
        (self.root / "docs" / "a.md").write_text("# A\n\ndoc text\n", encoding="utf-8")
        self.session = self.root / "sessions" / "s.jsonl"
        self.session.write_text(turn("user", "hello", 1), encoding="utf-8")

        cfg = Config(engine=EngineConfig(budget_tokens=800))
        cfg.sources = [
            SourceSpec(type="memory", path=[str(self.root / "memory" / "MEMORY.md")], priority=0.6),
            SourceSpec(type="files", path=str(self.root / "docs"), priority=0.4),
            SourceSpec(type="session", path=str(self.root / "sessions"), priority=0.45),
        ]
        self.engine = ContextEngine.from_config(cfg)
        self.engine.index()

    def tearDown(self):
        self.tmp.cleanup()

    def _ids(self, kind):
        return {c.id for c in self.engine.chunks if c.kind is kind}

    def test_append_to_session_updates_only_that_file(self):
        before_memory = self._ids(Kind.MEMORY)
        with self.session.open("a", encoding="utf-8") as fh:
            fh.write(turn("assistant", "gamma unique reply", 2))
        report = self.engine.refresh(force=True)
        self.assertEqual(report["changed"], 1)
        self.assertEqual(self._ids(Kind.MEMORY), before_memory)
        session_text = "\n".join(c.content for c in self.engine.chunks if c.kind is Kind.SESSION)
        self.assertIn("gamma unique reply", session_text)

    def test_modify_memory_replaces_old_chunk(self):
        old = [c for c in self.engine.chunks if c.kind is Kind.MEMORY]
        (self.root / "memory" / "MEMORY.md").write_text("# M\n\n## work\n- beta\n", encoding="utf-8")
        self.engine.refresh(force=True)
        new = [c for c in self.engine.chunks if c.kind is Kind.MEMORY]
        self.assertEqual(len(new), 1)
        self.assertIn("beta", new[0].content)
        self.assertNotEqual({c.id for c in old}, {c.id for c in new})

    def test_delete_removes_chunks(self):
        (self.root / "docs" / "a.md").unlink()
        report = self.engine.refresh(force=True)
        self.assertGreaterEqual(report["removed"], 1)
        self.assertFalse([c for c in self.engine.chunks if c.kind is Kind.DOC])

    def test_no_change_is_a_noop(self):
        report = self.engine.refresh(force=True)
        self.assertEqual(report["changed"], 0)
        self.assertEqual(report["chunks"], len(self.engine.chunks))

    def test_auto_refresh_picks_up_appends(self):
        self.engine.config.auto_refresh = True
        self.engine.config.refresh_interval_seconds = 0.0
        with self.session.open("a", encoding="utf-8") as fh:
            fh.write(turn("user", "delta-live marker", 3))
        hits = self.engine.search("delta-live", limit=5)
        self.assertTrue(any("delta-live marker" in h.chunk.content for h in hits))

    def test_auto_refresh_respects_interval(self):
        self.engine.config.auto_refresh = True
        self.engine.config.refresh_interval_seconds = 100.0
        self.engine.refresh(force=True)  # establish throttle baseline
        with self.session.open("a", encoding="utf-8") as fh:
            fh.write(turn("user", "epsilon marker", 4))
        self.engine.search("epsilon", limit=3)
        text = "\n".join(c.content for c in self.engine.chunks if c.kind is Kind.SESSION)
        self.assertNotIn("epsilon marker", text)
        self.engine.refresh(force=True)
        text = "\n".join(c.content for c in self.engine.chunks if c.kind is Kind.SESSION)
        self.assertIn("epsilon marker", text)


if __name__ == "__main__":
    unittest.main()
