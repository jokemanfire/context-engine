"""Per-class budget accounting in an assembled pack.

A caller should be able to see how much of the pack is operator-owned static
context and how much is runtime content, without walking every chunk.
"""

import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from context_engine.config import Config, EngineConfig, SourceSpec
from context_engine.engine import ContextEngine
from context_engine.interfaces.http import make_server


def turn(role, content, ts):
    return json.dumps({"role": role, "content": content, "timestamp": ts}) + "\n"


class PackClassBreakdownTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "docs").mkdir()
        (root / "docs" / "a.md").write_text("# 预算\n\ntoken budget marker static\n", encoding="utf-8")
        (root / "sessions").mkdir()
        (root / "sessions" / "s.jsonl").write_text(
            turn("user", "token budget marker dynamic", 1), encoding="utf-8"
        )
        cfg = Config(
            engine=EngineConfig(budget_tokens=800),
            sources=[
                SourceSpec(type="files", path=str(root / "docs")),
                SourceSpec(type="session", path=str(root / "sessions")),
            ],
        )
        self.engine = ContextEngine.from_config(cfg)
        self.engine.index()

    def tearDown(self):
        self.tmp.cleanup()

    def test_mixed_pack_splits_the_budget_by_class(self):
        bundle = self.engine.assemble("token budget marker", budget_tokens=800)
        self.assertTrue(bundle.chunks)
        self.assertEqual(set(bundle.by_class), {"static", "dynamic"})
        self.assertEqual(
            sum(b["chunks"] for b in bundle.by_class.values()), len(bundle.chunks)
        )
        self.assertLessEqual(sum(b["tokens"] for b in bundle.by_class.values()), bundle.used_tokens)
        self.assertIn("by_class", bundle.to_dict())

    def test_filtered_pack_reports_only_the_selected_class(self):
        bundle = self.engine.assemble("token budget marker", classes="static")
        self.assertEqual(set(bundle.by_class), {"static"})
        self.assertGreater(bundle.by_class["static"]["chunks"], 0)

    def test_empty_pack_has_no_class_buckets(self):
        bundle = self.engine.assemble("anything", scope="no-such-scope")
        self.assertEqual(bundle.by_class, {})


class PackClassHttpTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "docs").mkdir()
        (root / "docs" / "a.md").write_text("# A\n\nhttp marker static\n", encoding="utf-8")
        cfg = Config(sources=[SourceSpec(type="files", path=str(root / "docs"))])
        self.engine = ContextEngine.from_config(cfg)
        self.engine.index()
        self.server = make_server(self.engine, host="127.0.0.1", port=0, token="s3cret")
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def test_text_response_carries_the_class_split(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        body = json.dumps({"query": "http marker", "budget": 400}).encode()
        conn.request(
            "POST",
            "/v1/assemble",
            body=body,
            headers={"Authorization": "Bearer s3cret", "Content-Type": "application/json"},
        )
        resp = conn.getresponse()
        payload = json.loads(resp.read().decode() or "{}")
        conn.close()
        self.assertEqual(resp.status, 200)
        self.assertEqual(payload["by_class"]["static"]["chunks"], payload["chunks"])


if __name__ == "__main__":
    unittest.main()
