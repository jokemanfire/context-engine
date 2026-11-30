import tempfile
import unittest
from pathlib import Path

from context_engine.config import EngineConfig, SourceSpec, load_config
from context_engine.engine import ContextEngine
from context_engine.ir import ContextChunk, Kind
from context_engine.retrieval import (
    BM25Retriever,
    RetrievalConfig,
    RetrievalHit,
    RetrievalPipeline,
    build_pipeline,
    extract_entities,
    load_plugin,
)
from context_engine.config import Config

ROOT = Path(__file__).resolve().parents[1]


class StaticRetriever:
    def __init__(self, name, ranking):
        self.name = name
        self.ranking = list(ranking)

    def index(self, chunks):
        self.chunks = chunks

    def search(self, query, limit=50):
        return [
            RetrievalHit(cid, 1.0 / (i + 1), self.name, {"rank": i + 1})
            for i, cid in enumerate(self.ranking)
        ][:limit]


class AlphaRetriever:
    name = "alpha"

    def index(self, chunks):
        self.hits = [c.id for c in chunks if "alpha" in c.content]

    def search(self, query, limit=50):
        return [RetrievalHit(cid, 0.9, self.name, {"alpha": 1.0}) for cid in self.hits][:limit]


def chunk(title, content, kind=Kind.DOC):
    return ContextChunk(kind=kind, title=title, content=content)


class RetrievalTest(unittest.TestCase):
    def test_entities_include_identifiers_paths_and_cjk(self):
        ents = extract_entities('run `ctxe pack` with SKILL.md and 上下文引擎 v0.1.0')
        self.assertIn("ctxe pack", ents)
        self.assertIn("skill.md", ents)
        self.assertIn("上下文引擎", ents)
        self.assertIn("v0.1.0", ents)

    def test_entity_retriever_links_chunks_sharing_an_entity(self):
        c1 = chunk("a", "ctx_engine assembles packs")
        c2 = chunk("b", "zeren uses ctx_engine nightly")
        c3 = chunk("c", "cooking pasta with tomato")
        engine = ContextEngine([], EngineConfig())
        engine.chunks = [c1, c2, c3]
        hits = engine.search("ctx_engine", limit=2, strategies=["entity"])
        ids = {h.chunk.id for h in hits}
        self.assertEqual(ids, {c1.id, c2.id})
        self.assertEqual(hits[0].explain["strategy"], "entity")

    def test_rrf_fusion_prefers_agreement(self):
        a = StaticRetriever("a", ["c1", "c2"])
        b = StaticRetriever("b", ["c2", "c3"])
        pipeline = RetrievalPipeline([a, b], RetrievalConfig(strategies=["a", "b"], fusion="rrf"))
        pipeline.index([chunk("1", "x"), chunk("2", "y"), chunk("3", "z")])
        hits = pipeline.search("q")
        self.assertEqual(hits[0].chunk_id, "c2")
        self.assertIn("a", hits[0].explain)
        self.assertIn("b", hits[0].explain)

    def test_weighted_fusion_uses_weights(self):
        a = StaticRetriever("a", ["c1"])
        b = StaticRetriever("b", ["c2"])
        pipeline = RetrievalPipeline(
            [a, b], RetrievalConfig(strategies=["a", "b"], fusion="weighted", weights={"a": 3.0, "b": 1.0})
        )
        pipeline.index([chunk("1", "x")])
        hits = pipeline.search("q")
        self.assertEqual(hits[0].chunk_id, "c1")

    def test_runtime_registration_and_ad_hoc_strategy(self):
        engine = ContextEngine([], EngineConfig())
        engine.chunks = [chunk("a", "alpha body"), chunk("b", "beta body")]
        engine.register_retriever("alpha", AlphaRetriever)
        hits = engine.search("anything", limit=2, strategies=["alpha"])
        self.assertEqual(hits[0].chunk.title, "a")
        self.assertEqual(hits[0].explain["strategy"], "alpha")

    def test_plugin_loader(self):
        retriever = load_plugin("context_engine.retrieval:BM25Retriever")
        self.assertEqual(retriever.name, "bm25")

    def test_unknown_strategy_is_explicit(self):
        engine = ContextEngine([], EngineConfig())
        engine.chunks = [chunk("a", "x")]
        with self.assertRaises(ValueError) as ctx:
            engine.search("x", strategies=["no-such-retriever"])
        self.assertIn("available", str(ctx.exception))

    def test_config_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "context-engine.toml"
            cfg = Config(
                sources=[SourceSpec(type="files", path=str(ROOT / "examples" / "demo_data" / "docs"))],
                engine=EngineConfig(),
            )
            cfg.engine.retrieval = RetrievalConfig(
                strategies=["bm25", "entity"], fusion="rrf", weights={"bm25": 2.0}, plugins=[]
            )
            path.write_text(cfg.to_toml(), encoding="utf-8")
            loaded = load_config(path)
            self.assertEqual(loaded.engine.retrieval.strategies, ["bm25", "entity"])
            self.assertEqual(loaded.engine.retrieval.fusion, "rrf")
            self.assertEqual(loaded.engine.retrieval.weights["bm25"], 2.0)

    def test_demo_config_uses_two_channels(self):
        cfg = load_config(ROOT / "examples" / "context-engine.toml")
        self.assertEqual(cfg.engine.retrieval.strategies, ["bm25", "entity"])
        engine = ContextEngine.from_config(cfg)
        engine.index()
        hits = engine.search("上下文引擎 预算", limit=3)
        self.assertEqual(hits[0].explain["strategy"], "fused")
        self.assertIn("bm25", hits[0].explain)
        self.assertIn("entity", hits[0].explain)


if __name__ == "__main__":
    unittest.main()
