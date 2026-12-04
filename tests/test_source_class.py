"""Static vs dynamic input sources.

A source is either:

* ``static`` -- only changes when an operator edits it (docs, instructions,
  skill manuals), or
* ``dynamic`` -- changes while the engine runs (session logs, memory files the
  agent rewrites).

The split is part of the external interface: `/v1/sources`, `stats.by_class`,
`search`/`assemble` class filters and the CLI all expose it.
"""

import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from context_engine.config import Config, EngineConfig, SourceSpec, load_config
from context_engine.engine import ContextEngine
from context_engine.interfaces.http import make_server


def turn(role, content, ts):
    return json.dumps({"role": role, "content": content, "timestamp": ts}) + "\n"


def build_config(root: Path) -> Config:
    return Config(
        engine=EngineConfig(budget_tokens=800),
        sources=[
            SourceSpec(type="files", path=str(root / "docs"), priority=0.5),
            SourceSpec(type="memory", path=[str(root / "MEMORY.md")], priority=0.6),
            SourceSpec(type="session", path=str(root / "sessions"), priority=0.45),
        ],
    )


class SourceClassTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "docs").mkdir()
        (self.root / "docs" / "runbook.md").write_text("# 回滚\n\n先看日志。\n", encoding="utf-8")
        (self.root / "MEMORY.md").write_text("# Mem\n\n## work\n- alpha marker\n", encoding="utf-8")
        (self.root / "sessions").mkdir()
        (self.root / "sessions" / "s.jsonl").write_text(
            turn("user", "session marker gamma", 1), encoding="utf-8"
        )
        self.engine = ContextEngine.from_config(build_config(self.root))
        self.engine.index()

    def tearDown(self):
        self.tmp.cleanup()

    def test_adapter_defaults_split_static_and_dynamic(self):
        rows = {row["type"]: row for row in self.engine.sources_report()}
        self.assertEqual(rows["files"]["class"], "static")
        self.assertEqual(rows["memory"]["class"], "dynamic")
        self.assertEqual(rows["session"]["class"], "dynamic")

    def test_stats_counts_sources_chunks_and_tokens_per_class(self):
        stats = self.engine.stats()
        by_class = stats["by_class"]
        self.assertEqual(by_class["static"]["sources"], 1)
        self.assertEqual(by_class["dynamic"]["sources"], 2)
        self.assertEqual(
            by_class["static"]["chunks"] + by_class["dynamic"]["chunks"], stats["chunks"]
        )
        self.assertEqual(
            by_class["static"]["tokens"] + by_class["dynamic"]["tokens"], stats["total_tokens"]
        )
        self.assertEqual(by_class["static"]["chunks"], 1)
        specs = {row["type"]: row for row in stats["source_specs"]}
        self.assertEqual(specs["memory"]["class"], "dynamic")
        self.assertEqual(specs["files"]["class"], "static")
        self.assertEqual(
            sum(row["chunks"] for row in self.engine.sources_report()), stats["chunks"]
        )

    def test_search_and_assemble_filter_by_class(self):
        static_hits = self.engine.search("marker", limit=20, classes="static")
        dynamic_hits = self.engine.search("marker", limit=20, classes=["dynamic"])
        self.assertTrue(static_hits)
        self.assertTrue(dynamic_hits)
        self.assertTrue(all(h.chunk.metadata["source_class"] == "static" for h in static_hits))
        self.assertTrue(all(h.chunk.metadata["source_class"] == "dynamic" for h in dynamic_hits))
        self.assertIn("alpha", " ".join(h.chunk.content for h in dynamic_hits))

        bundle = self.engine.assemble("marker", budget_tokens=800, classes="static")
        self.assertTrue(bundle.chunks)
        self.assertTrue(all(c.chunk.metadata["source_class"] == "static" for c in bundle.chunks))

    def test_unknown_class_is_rejected(self):
        with self.assertRaises(ValueError):
            self.engine.search("marker", classes="frozen")

    def test_explicit_class_overrides_the_adapter_default(self):
        cfg = build_config(self.root)
        cfg.sources[0].source_class = "dynamic"
        engine = ContextEngine.from_config(cfg)
        engine.index()
        rows = {row["type"]: row for row in engine.sources_report()}
        self.assertEqual(rows["files"]["class"], "dynamic")
        self.assertEqual(engine.stats()["by_class"]["static"]["sources"], 0)

    def test_refresh_keeps_the_class_of_appended_chunks(self):
        session = self.root / "sessions" / "s.jsonl"
        with session.open("a", encoding="utf-8") as fh:
            fh.write("{\"role\": \"assistant\", \"content\": \"late marker\", \"timestamp\": 2}\n")
        self.engine.refresh(force=True)
        dynamic = [c for c in self.engine.chunks if c.metadata.get("source_class") == "dynamic"]
        self.assertTrue(any("late marker" in c.content for c in dynamic))
        self.assertEqual(len(dynamic), sum(1 for c in self.engine.chunks if c.kind.value != "doc"))


class SourceClassConfigTest(unittest.TestCase):
    def test_class_is_parsed_and_round_trips_through_toml(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "context-engine.toml"
            path.write_text(
                'name = "t"\n\n'
                '[[sources]]\n'
                'type = "files"\n'
                'path = "docs"\n'
                'class = "dynamic"\n',
                encoding="utf-8",
            )
            cfg = load_config(path)
            self.assertEqual(cfg.sources[0].source_class, "dynamic")
            rendered = cfg.to_toml()
            self.assertIn('class = "dynamic"', rendered)
            again = Config.from_dict({"sources": [{"type": "files", "path": "x", "class": "dynamic"}]})
            self.assertEqual(again.sources[0].source_class, "dynamic")

    def test_omitted_class_means_adapter_default(self):
        cfg = Config.from_dict({"sources": [{"type": "files", "path": "x"}]})
        self.assertEqual(cfg.sources[0].source_class, "auto")

    def test_invalid_class_is_rejected_at_load(self):
        with self.assertRaises(ValueError):
            Config.from_dict({"sources": [{"type": "files", "path": "x", "class": "sometimes"}]})


class SourceClassHttpTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "docs").mkdir()
        (root / "docs" / "a.md").write_text("# A\n\nstatic marker\n", encoding="utf-8")
        (root / "sessions").mkdir()
        (root / "sessions" / "s.jsonl").write_text(turn("user", "dynamic marker", 1), encoding="utf-8")
        cfg = Config(sources=[
            SourceSpec(type="files", path=str(root / "docs")),
            SourceSpec(type="session", path=str(root / "sessions")),
        ])
        self.engine = ContextEngine.from_config(cfg)
        self.engine.index()
        self.server = make_server(self.engine, host="127.0.0.1", port=0, token="s3cret")
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def request(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        raw = json.dumps(body).encode() if body is not None else None
        headers = {"Authorization": "Bearer s3cret"}
        if raw is not None:
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=raw, headers=headers)
        resp = conn.getresponse()
        payload = json.loads(resp.read().decode() or "{}")
        conn.close()
        return resp.status, payload

    def test_sources_endpoint_reports_class_and_split(self):
        status, payload = self.request("GET", "/v1/sources")
        self.assertEqual(status, 200)
        self.assertEqual([r["class"] for r in payload["by_class"]["static"]], ["static"])
        self.assertEqual([r["class"] for r in payload["by_class"]["dynamic"]], ["dynamic"])
        self.assertEqual(
            sorted(r["type"] for r in payload["sources"]), ["files", "session"]
        )

    def test_stats_exposes_by_class(self):
        status, payload = self.request("GET", "/v1/stats")
        self.assertEqual(status, 200)
        self.assertEqual(payload["by_class"]["static"]["chunks"], 1)
        self.assertGreaterEqual(payload["by_class"]["dynamic"]["chunks"], 1)

    def test_search_filters_by_class_and_rejects_unknown(self):
        status, payload = self.request("POST", "/v1/search", {"query": "marker", "classes": ["static"]})
        self.assertEqual(status, 200)
        self.assertEqual(
            {hit["metadata"]["source_class"] for hit in payload["hits"]}, {"static"}
        )
        status, payload = self.request("POST", "/v1/search", {"query": "marker", "classes": ["frozen"]})
        self.assertEqual(status, 400)
        self.assertIn("frozen", payload["error"])

    def test_assemble_filters_by_class(self):
        status, payload = self.request(
            "POST", "/v1/assemble", {"query": "marker", "classes": ["dynamic"], "format": "json"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(
            {chunk["metadata"]["source_class"] for chunk in payload["chunks"]}, {"dynamic"}
        )


if __name__ == "__main__":
    unittest.main()
