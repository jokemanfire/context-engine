import unittest

from context_engine.ir import ContextBundle, ContextChunk, Kind, PackedChunk, Provenance
from context_engine.tokenizer import count_tokens, estimate_tokens, truncate_to_tokens


class TokenizerTest(unittest.TestCase):
    def test_cjk_is_denser_than_ascii(self):
        self.assertGreater(estimate_tokens("上下文引擎"), estimate_tokens("abcdef"))
        self.assertEqual(estimate_tokens(""), 0)

    def test_truncate_never_exceeds_budget(self):
        text = "上下文" * 500
        out = truncate_to_tokens(text, 100)
        self.assertLessEqual(count_tokens(out), 120)
        self.assertIn("truncated", out)


class ChunkTest(unittest.TestCase):
    def test_id_is_content_addressed(self):
        a = ContextChunk(kind=Kind.MEMORY, title="t", content="hello")
        b = ContextChunk(kind=Kind.MEMORY, title="t", content="hello")
        c = ContextChunk(kind=Kind.MEMORY, title="t", content="hello2")
        self.assertEqual(a.id, b.id)
        self.assertNotEqual(a.id, c.id)

    def test_roundtrip(self):
        chunk = ContextChunk(
            kind=Kind.SKILL,
            title="ctx",
            content="body",
            scope="project",
            priority=0.8,
            tags=["a"],
            provenance=Provenance(source="skills", path="/x/SKILL.md", locator="intro", mtime=1.5),
            updated_at=1.5,
            metadata={"k": "v"},
        )
        restored = ContextChunk.from_dict(chunk.to_dict())
        self.assertEqual(restored.id, chunk.id)
        self.assertEqual(restored.kind, Kind.SKILL)
        self.assertEqual(restored.tags, ["a"])


class BundleTest(unittest.TestCase):
    def test_render_is_compact_but_keeps_provenance(self):
        chunk = ContextChunk(
            kind=Kind.MEMORY,
            title="工作方式",
            content="- 先给结论",
            provenance=Provenance(source="memory", path="/home/u/MEMORY.md", locator="工作方式"),
        )
        bundle = ContextBundle(query="q", chunks=[PackedChunk(chunk, 0.9)], budget_tokens=100, used_tokens=20)
        text = bundle.render()
        self.assertIn("--- [memory] 工作方式 @ MEMORY.md#工作方式", text)
        self.assertIn("budget=100", text)
        self.assertNotIn("/home/u", text)


if __name__ == "__main__":
    unittest.main()
