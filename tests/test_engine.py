import unittest
from pathlib import Path

from context_engine.config import EngineConfig, SourceSpec, load_config
from context_engine.engine import ContextEngine
from context_engine.ir import ContextChunk, Kind, Provenance
from context_engine.dedup import dedupe
from context_engine.rank import Ranker

ROOT = Path(__file__).resolve().parents[1]


class DemoEngineTest(unittest.TestCase):
    def setUp(self):
        cfg = load_config(ROOT / "examples" / "context-engine.toml")
        self.engine = ContextEngine.from_config(cfg)
        self.engine.index()

    def test_index_covers_all_kinds(self):
        kinds = {c.kind for c in self.engine.chunks}
        self.assertTrue({Kind.MEMORY, Kind.SKILL, Kind.SESSION, Kind.DOC} <= kinds, kinds)
        self.assertGreater(len(self.engine.chunks), 6)

    def test_search_is_ranked_and_kind_filtered(self):
        hits = self.engine.search("上下文小模型 蒸馏", limit=3)
        self.assertEqual(len(hits), 3)
        self.assertGreaterEqual(hits[0].score, hits[-1].score)
        only_skill = self.engine.search("预算", limit=5, kinds=["skill"])
        self.assertTrue(only_skill)
        self.assertTrue(all(h.chunk.kind is Kind.SKILL for h in only_skill))

    def test_assemble_respects_budget(self):
        for budget in (80, 150, 400, 1200):
            bundle = self.engine.assemble("上下文引擎 预算 去重", budget_tokens=budget)
            self.assertTrue(bundle.chunks, budget)
            self.assertLessEqual(bundle.used_tokens, budget, budget)
            self.assertIn("budget=", bundle.render())

    def test_assemble_dedupes_identical_chunks(self):
        engine = ContextEngine([], EngineConfig(budget_tokens=500))
        item = ContextChunk(kind=Kind.MEMORY, title="a", content="same body " * 20)
        twin = ContextChunk(kind=Kind.MEMORY, title="b", content="same body " * 20)
        other = ContextChunk(kind=Kind.MEMORY, title="c", content="完全不同的一段内容")
        engine.chunks = [item, twin, other]
        bundle = engine.assemble("same body", budget_tokens=500)
        reasons = [d["reason"] for d in bundle.dropped]
        self.assertIn("duplicate", reasons)
        self.assertEqual(sum(1 for p in bundle.chunks if "same body" in p.chunk.content), 1)

    def test_exact_skill_is_atomic_and_flagged(self):
        bundle = self.engine.assemble("上下文引擎 预算 去重", budget_tokens=80)
        self.assertLessEqual(bundle.used_tokens, 80)
        # The index card is cheap and survives; the exact body must not be cut.
        exact = [p for p in bundle.chunks if p.chunk.fidelity.value == "exact"]
        self.assertEqual(exact, [])
        self.assertTrue(bundle.violations)
        self.assertTrue(any(p.chunk.metadata.get("role") == "index" for p in bundle.chunks))

    def test_strict_mode_raises_instead_of_dropping(self):
        from context_engine.errors import ProtectionError

        with self.assertRaises(ProtectionError):
            self.engine.assemble("上下文引擎 预算 去重", budget_tokens=80, on_protected_overflow="raise")

    def test_persistence_roundtrip(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = self.engine.save(Path(tmp) / "index.json")
            other = ContextEngine([], self.engine.config)
            other.load(path)
            self.assertEqual(len(other.chunks), len(self.engine.chunks))

    def test_stats(self):
        stats = self.engine.stats()
        self.assertEqual(stats["sources"], 4)
        self.assertEqual(sum(stats["by_kind"].values()), stats["chunks"])


class RankerTest(unittest.TestCase):
    def test_kind_weight_matters_without_query(self):
        high = ContextChunk(kind=Kind.INSTRUCTION, title="rules", content="x")
        low = ContextChunk(kind=Kind.SESSION, title="chat", content="x")
        ranked = Ranker().score("", [low, high])
        self.assertEqual(ranked[0].chunk.kind, Kind.INSTRUCTION)

    def test_dedupe_threshold(self):
        a = ContextChunk(kind=Kind.MEMORY, title="a", content="alpha beta gamma delta epsilon zeta eta theta")
        b = ContextChunk(kind=Kind.MEMORY, title="b", content="alpha beta gamma delta epsilon zeta eta theta")
        from context_engine.ir import PackedChunk

        kept, dropped = dedupe([PackedChunk(a, 0.9), PackedChunk(b, 0.8)], 0.85)
        self.assertEqual(len(kept), 1)
        self.assertEqual(dropped[0]["reason"], "duplicate")


if __name__ == "__main__":
    unittest.main()
