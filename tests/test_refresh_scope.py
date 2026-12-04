"""Scoped refresh: rescan one source class without lying about the other.

`auto_refresh` and the watch loop now rescan dynamic inputs only; static
inputs are operator-edited, so re-reading them on every search is wasted work.
The invariant these tests pin: a scoped refresh never marks an out-of-scope
file as current, so a later full refresh still sees its pending change.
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


class ScopedRefreshTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "docs").mkdir()
        self.doc = self.root / "docs" / "runbook.md"
        self.doc.write_text("# 回滚\n\nfirst doc marker\n", encoding="utf-8")
        (self.root / "sessions").mkdir()
        self.session = self.root / "sessions" / "s.jsonl"
        self.session.write_text(turn("user", "first session marker", 1), encoding="utf-8")
        cfg = Config(
            engine=EngineConfig(budget_tokens=800),
            sources=[
                SourceSpec(type="files", path=str(self.root / "docs")),
                SourceSpec(type="session", path=str(self.root / "sessions")),
            ],
        )
        self.engine = ContextEngine.from_config(cfg)
        self.engine.index()

    def tearDown(self):
        self.tmp.cleanup()

    def contents(self):
        return "\n".join(c.content for c in self.engine.chunks)

    def test_dynamic_refresh_ignores_a_static_edit_until_a_full_refresh(self):
        self.doc.write_text("# 回滚\n\nsecond doc marker\n", encoding="utf-8")
        report = self.engine.refresh(force=True, classes="dynamic")
        self.assertEqual(report["changed"], 0)
        self.assertNotIn("second doc marker", self.contents())

        report = self.engine.refresh(force=True)
        self.assertEqual(report["changed"], 1)
        self.assertIn("second doc marker", self.contents())

    def test_static_refresh_ignores_a_session_append_until_a_full_refresh(self):
        with self.session.open("a", encoding="utf-8") as fh:
            fh.write(turn("user", "late session marker", 2))
        report = self.engine.refresh(force=True, classes="static")
        self.assertEqual(report["changed"], 0)
        self.assertNotIn("late session marker", self.contents())

        self.engine.refresh(force=True)
        self.assertIn("late session marker", self.contents())

    def test_scoped_refresh_does_not_advance_the_cache_signature(self):
        with tempfile.TemporaryDirectory() as cache_dir:
            cfg = Config(
                engine=EngineConfig(budget_tokens=800, cache_path=str(Path(cache_dir) / "i.sqlite")),
                sources=[
                    SourceSpec(type="files", path=str(self.root / "docs")),
                    SourceSpec(type="session", path=str(self.root / "sessions")),
                ],
            )
            engine = ContextEngine.from_config(cfg)
            engine.index()
            self.doc.write_text("# 回滚\n\ncached doc marker\n", encoding="utf-8")
            engine.refresh(force=True, classes="dynamic")

            # A restart must not trust a cache whose signature predates the
            # static edit: it rescans and sees the new content.
            again = ContextEngine.from_config(cfg)
            again.index()
            self.assertIn("cached doc marker", "\n".join(c.content for c in again.chunks))

    def test_unknown_class_is_a_value_error(self):
        with self.assertRaises(ValueError):
            self.engine.refresh(force=True, classes="frozen")


class AutoRefreshScopeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "docs").mkdir()
        self.doc = self.root / "docs" / "a.md"
        self.doc.write_text("# A\n\ndoc first\n", encoding="utf-8")
        (self.root / "sessions").mkdir()
        self.session = self.root / "sessions" / "s.jsonl"
        self.session.write_text(turn("user", "session first", 1), encoding="utf-8")
        self.cfg = Config(
            engine=EngineConfig(auto_refresh=True, refresh_interval_seconds=0.0),
            sources=[
                SourceSpec(type="files", path=str(self.root / "docs")),
                SourceSpec(type="session", path=str(self.root / "sessions")),
            ],
        )
        self.engine = ContextEngine.from_config(self.cfg)
        self.engine.index()

    def tearDown(self):
        self.tmp.cleanup()

    def text(self):
        return "\n".join(c.content for c in self.engine.chunks)

    def test_auto_refresh_picks_up_dynamic_but_not_static(self):
        self.doc.write_text("# A\n\ndoc second\n", encoding="utf-8")
        with self.session.open("a", encoding="utf-8") as fh:
            fh.write(turn("user", "session second", 2))
        self.engine.search("second", limit=5)
        text = self.text()
        self.assertIn("session second", text)
        self.assertNotIn("doc second", text)

    def test_auto_refresh_static_opt_in(self):
        self.engine.config.auto_refresh_static = True
        self.doc.write_text("# A\n\ndoc third\n", encoding="utf-8")
        self.engine.search("third", limit=5)
        self.assertIn("doc third", self.text())

    def test_a_stack_without_dynamic_sources_still_refreshes_static(self):
        cfg = Config(
            engine=EngineConfig(auto_refresh=True, refresh_interval_seconds=0.0),
            sources=[SourceSpec(type="files", path=str(self.root / "docs"))],
        )
        engine = ContextEngine.from_config(cfg)
        engine.index()
        self.doc.write_text("# A\n\ndoc fourth\n", encoding="utf-8")
        engine.search("fourth", limit=5)
        self.assertIn("doc fourth", "\n".join(c.content for c in engine.chunks))


class ScopedReindexHttpTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "docs").mkdir()
        self.doc = root / "docs" / "a.md"
        self.doc.write_text("# A\n\nfirst\n", encoding="utf-8")
        (root / "sessions").mkdir()
        self.session = root / "sessions" / "s.jsonl"
        self.session.write_text(turn("user", "first", 1), encoding="utf-8")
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

    def request(self, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        raw = json.dumps(body).encode() if body is not None else None
        headers = {"Authorization": "Bearer s3cret"}
        if raw is not None:
            headers["Content-Type"] = "application/json"
        conn.request("POST", path, body=raw, headers=headers)
        resp = conn.getresponse()
        payload = json.loads(resp.read().decode() or "{}")
        conn.close()
        return resp.status, payload

    def test_reindex_can_scope_to_static(self):
        self.doc.write_text("# A\n\nsecond doc\n", encoding="utf-8")
        with self.session.open("a", encoding="utf-8") as fh:
            fh.write(turn("user", "second session", 2))
        status, payload = self.request("/v1/reindex", {"classes": ["static"]})
        self.assertEqual(status, 200)
        self.assertEqual(payload["scoped"], ["static"])
        self.assertEqual(payload["changed"], 1)
        text = "\n".join(c.content for c in self.engine.chunks)
        self.assertIn("second doc", text)
        self.assertNotIn("second session", text)

    def test_unknown_reindex_class_is_a_400(self):
        status, payload = self.request("/v1/reindex", {"classes": ["frozen"]})
        self.assertEqual(status, 400)
        self.assertIn("frozen", payload["error"])


if __name__ == "__main__":
    unittest.main()
