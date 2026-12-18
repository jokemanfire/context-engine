"""Pluggable compression: model backends, the fidelity guard, and fallback.

The point of these tests is the contract, not the model: a compressor may be
whatever, but it must never drop an ``!exact`` section or a code fence, and it
must say so (fallback) instead of shipping a lossy pack.
"""

from __future__ import annotations

import unittest

from context_engine.compressors import CompressSpec, build_compressor
from context_engine.distill.llm import CommandStudent, GuardedCompressor, LlmStudent
from context_engine.errors import ProtectionError

PACK = (
    "--- [doc] riscv64适配 / 插件适配结论\n"
    "自研插件 11 个：9 可行 / 2 不可行。开源插件 10 个：10 可运行。\n"
    "--- [skill] deploy @ scripts/check.py !exact\n"
    "always run scripts/check.py before touching the node\n"
)


def _llm(reply: str, name: str = "llm") -> LlmStudent:
    return LlmStudent(
        base_url="http://127.0.0.1:9",
        model="fake",
        complete=lambda system, user, max_tokens: reply,
    )


class CompressorSelectionTest(unittest.TestCase):
    def test_default_is_extractive(self) -> None:
        comp = build_compressor(CompressSpec())
        self.assertIn("heuristic", comp.name)

    def test_spec_parsing(self) -> None:
        spec = CompressSpec.from_dict(
            {
                "model": "command",
                "command": ["my-model", "--stdin"],
                "timeout": 12,
                "fallback": "heuristic",
            }
        )
        self.assertEqual(spec.model, "command")
        self.assertEqual(spec.command, ["my-model", "--stdin"])
        self.assertEqual(spec.timeout, 12.0)
        self.assertEqual(spec.fallback, "heuristic")

    def test_model_override_wins(self) -> None:
        command = ["cat"]
        comp = build_compressor(CompressSpec(model="heuristic", command=command), "command")
        self.assertEqual(comp.name, "command")
        self.assertEqual(comp.inner.command, command)

    def test_command_backend_runs(self) -> None:
        comp = build_compressor(
            CompressSpec(model="command", command=["cat"], fallback="heuristic")
        )
        out = comp.compress(PACK, 400)
        self.assertEqual(out.strip(), PACK.strip())


class GuardTest(unittest.TestCase):
    def test_model_output_passes_through_when_contract_holds(self) -> None:
        reply = (
            "--- [doc] riscv64适配 / 插件适配结论\n自研 9/11 可行；开源 10/10 可运行。\n"
            "--- [skill] deploy @ scripts/check.py !exact\n"
            "always run scripts/check.py before touching the node\n"
        )
        comp = GuardedCompressor(_llm(reply))
        out = comp.compress(PACK, 400)
        self.assertIn("always run scripts/check.py", out)
        self.assertEqual(comp.last, "inner")

    def test_dropped_exact_section_falls_back(self) -> None:
        bad = "--- [doc] riscv64适配 / 插件适配结论\n自研 9/11 可行。\n"  # 丢了 !exact 块
        comp = GuardedCompressor(_llm(bad), fallback=build_compressor(CompressSpec()))
        out = comp.compress(PACK, 400)
        self.assertIn("always run scripts/check.py", out)
        self.assertEqual(comp.last, "fallback")

    def test_dropped_exact_section_raises_without_fallback(self) -> None:
        bad = "nothing useful\n"
        comp = GuardedCompressor(_llm(bad))
        with self.assertRaises(ProtectionError):
            comp.compress(PACK, 400)

    def test_over_budget_raises(self) -> None:
        comp = GuardedCompressor(_llm(PACK * 20))
        with self.assertRaises(ProtectionError):
            comp.compress(PACK, 5)

    def test_missing_api_key_falls_back(self) -> None:
        comp = build_compressor(
            CompressSpec(model="llm", api_key_env="CTXE_TEST_KEY_MISSING", fallback="heuristic")
        )
        out = comp.compress(PACK, 400)
        self.assertTrue(out.strip())
        self.assertEqual(comp.last, "fallback")

    def test_command_failure_falls_back(self) -> None:
        comp = build_compressor(
            CompressSpec(model="command", command=["false"], fallback="heuristic")
        )
        out = comp.compress(PACK, 400)
        self.assertTrue(out.strip())
        self.assertEqual(comp.last, "fallback")


class EngineBackendTest(unittest.TestCase):
    def test_engine_reports_backend_and_fallback(self) -> None:
        from context_engine.config import EngineConfig
        from context_engine.engine import ContextEngine

        cfg = EngineConfig()
        cfg.compress = CompressSpec(
            model="llm", api_key_env="CTXE_TEST_KEY_MISSING", fallback="heuristic"
        )
        engine = ContextEngine([], cfg)
        result = engine.compress(PACK, max_tokens=400)
        self.assertEqual(result["compressor"], "llm")
        self.assertTrue(result["fallback_used"])
        self.assertFalse(result["restorable"])  # archive_dir unset


if __name__ == "__main__":
    unittest.main()
