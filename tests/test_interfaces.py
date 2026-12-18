import json
import os
import subprocess
import sys
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from context_engine.config import load_config
from context_engine.engine import ContextEngine
from context_engine.interfaces.http import make_server

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "examples" / "context-engine.toml"


class HttpTest(unittest.TestCase):
    def setUp(self):
        self.engine = ContextEngine.from_config(load_config(CONFIG))
        self.engine.index()
        self.server = make_server(self.engine, "127.0.0.1", 0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def _get(self, path):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=10) as resp:
            return json.loads(resp.read())

    def _post(self, path, payload):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read())

    def test_health_and_stats(self):
        self.assertEqual(self._get("/healthz")["status"], "ok")
        stats = self._get("/v1/stats")
        self.assertGreater(stats["chunks"], 0)

    def test_retrievers_endpoint_and_strategy_override(self):
        data = self._get("/v1/retrievers")
        self.assertIn("bm25", data["available"])
        self.assertEqual(data["configured"]["strategies"], ["bm25", "entity"])
        hits = self._post("/v1/search", {"query": "上下文引擎", "limit": 2, "strategies": ["entity"]})["hits"]
        self.assertEqual(len(hits), 2)
        self.assertEqual(hits[0]["explain"]["strategy"], "entity")

    def test_search_and_assemble(self):
        hits = self._post("/v1/search", {"query": "预算", "limit": 3})["hits"]
        self.assertEqual(len(hits), 3)
        packed = self._post("/v1/assemble", {"query": "预算如何控制", "budget": 300})
        self.assertLessEqual(packed["budget_tokens"], 300)
        self.assertIn("context-pack", packed["text"])
        self.assertLessEqual(packed["used_tokens"], 300)

    def test_compress_endpoint(self):
        out = self._post("/v1/compress", {"query": "预算", "max_tokens": 800})
        self.assertIn("metrics", out)
        self.assertLess(out["metrics"]["compression_ratio"], 1.0)
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._post("/v1/compress", {"query": "预算", "max_tokens": 100})
        self.assertEqual(ctx.exception.code, 409)
        detail = json.loads(ctx.exception.read())
        self.assertEqual(detail["type"], "ProtectionError")


class McpTest(unittest.TestCase):
    def test_stdio_roundtrip(self):
        messages = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "context_search", "arguments": {"query": "预算", "limit": 2}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
             "params": {"name": "context_stats", "arguments": {}}},
        ]
        stdin = "\n".join(json.dumps(m) for m in messages) + "\n"
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
        proc = subprocess.run(
            [sys.executable, "-m", "context_engine.interfaces.cli", "mcp", "-c", str(CONFIG)],
            input=stdin, capture_output=True, text=True, timeout=120, env=env, cwd=str(ROOT),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        responses = {r["id"]: r for r in (json.loads(line) for line in proc.stdout.splitlines() if line.strip())}
        self.assertEqual(responses[1]["result"]["serverInfo"]["name"], "context-engine")
        names = {tool["name"] for tool in responses[2]["result"]["tools"]}
        self.assertEqual(
            names,
            {
                "context_search",
                "context_assemble",
                "context_compress",
                "context_decompress",
                "context_archive_search",
                "context_cache_report",
                "context_stats",
                "context_sources",
                "context_feedback",
            },
        )
        hits = json.loads(responses[3]["result"]["content"][0]["text"])
        self.assertEqual(len(hits), 2)
        stats = json.loads(responses[4]["result"]["content"][0]["text"])
        self.assertGreater(stats["chunks"], 0)


if __name__ == "__main__":
    unittest.main()
