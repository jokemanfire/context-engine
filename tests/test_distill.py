import json
import tempfile
import unittest
from pathlib import Path

from context_engine.config import load_config
from context_engine.distill.compress import HeuristicStudent
from context_engine.distill.dataset import SYSTEM_PROMPT, build_records, write_jsonl
from context_engine.distill.evaluate import evaluate_compression, key_facts
from context_engine.distill.integrity import verify_preservation
from context_engine.engine import ContextEngine
from context_engine.errors import ProtectionError
from context_engine.ir import ContextBundle, Fidelity
from context_engine.tokenizer import count_tokens

ROOT = Path(__file__).resolve().parents[1]


class DistillTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = ContextEngine.from_config(load_config(ROOT / "examples" / "context-engine.toml"))
        cls.engine.index()
        cls.full = cls.engine.assemble("上下文引擎 预算 蒸馏", budget_tokens=800)
        cls.pack = cls.full.render()
        cls.compressible = ContextBundle(
            query=cls.full.query,
            chunks=[p for p in cls.full.chunks if p.chunk.fidelity is not Fidelity.EXACT],
            budget_tokens=cls.full.budget_tokens,
        ).render()

    def test_exact_skill_is_never_partially_compressed(self):
        with self.assertRaises(ProtectionError):
            HeuristicStudent().compress(self.pack, 200)
        out = HeuristicStudent(allow_overflow=True).compress(self.pack, 100)
        self.assertEqual(out.strip(), self.pack.strip())

    def test_compressor_reduces_tokens_and_keeps_headers(self):
        out = HeuristicStudent().compress(self.compressible, 300)
        self.assertLess(count_tokens(out), count_tokens(self.compressible))
        self.assertLessEqual(count_tokens(out), 330)
        self.assertIn("[context-pack]", out)
        self.assertIn("--- [", out)

    def test_tight_budget_is_still_respected(self):
        out = HeuristicStudent().compress(self.compressible, 80)
        self.assertLessEqual(count_tokens(out), 90)

    def test_integrity_of_a_full_pack(self):
        out = HeuristicStudent().compress(self.pack, 800)
        report = verify_preservation(self.pack, out)
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["protected_blocks"], 4)  # index card + 3 body sections

    def test_code_fences_are_protected(self):
        text = "[context-pack] query=\"q\" budget=300 used=100 chunks=1\n--- [doc] sample @ x.md\nrun this:\n\n```bash\nctxe pack \"q\" --budget 600\n```\n"
        out = HeuristicStudent().compress(text, 100)
        self.assertIn('ctxe pack "q" --budget 600', out)

    def test_key_facts(self):
        facts = key_facts("预算是 1200 tokens，文件 /data/x，函数 assemble。")
        self.assertIn("1200", facts)
        self.assertIn("assemble", facts)

    def test_evaluate(self):
        out = HeuristicStudent().compress(self.compressible, 300)
        metrics = evaluate_compression(self.compressible, out)
        self.assertLess(metrics["compression_ratio"], 1.0)
        self.assertGreater(metrics["facts_kept"], 0)

    def test_dataset_rows_are_chat_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            records = list(build_records(self.engine, ["预算如何控制", "为什么统一上下文引擎"], HeuristicStudent(), target_tokens=200))
            self.assertTrue(records)
            first = records[0]
            self.assertEqual([m["role"] for m in first["messages"]], ["system", "user", "assistant"])
            self.assertEqual(first["messages"][0]["content"], SYSTEM_PROMPT)
            self.assertTrue(first["meta"]["chunk_ids"])
            self.assertGreater(first["meta"]["exact_excluded"], 0)
            self.assertTrue(first["meta"]["integrity"]["ok"])
            self.assertLessEqual(first["meta"]["target_tokens"], first["meta"]["source_tokens"])
            path = Path(tmp) / "train.jsonl"
            n = write_jsonl(records, path)
            self.assertEqual(n, len(records))
            loaded = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(loaded), n)


if __name__ == "__main__":
    unittest.main()
