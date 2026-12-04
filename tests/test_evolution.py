"""Opt-in self-evolution: feedback, preview, promotion, and the off switch."""

import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from context_engine.config import Config, EngineConfig, SourceSpec, load_config
from context_engine.engine import ContextEngine
from context_engine.evolution import EvolutionDisabled, EvolutionError
from context_engine.interfaces.http import make_server


def build(root: Path, *, enabled: bool, min_samples: int = 1) -> Config:
    docs = root / "docs"
    docs.mkdir(exist_ok=True)
    (docs / "a.md").write_text("# Budget\n\nbudget marker text\n", encoding="utf-8")
    cfg = Config(
        engine=EngineConfig(budget_tokens=400),
        sources=[SourceSpec(type="files", path=str(docs))],
    )
    cfg.evolution.enabled = enabled
    cfg.evolution.min_samples = min_samples
    cfg.evolution.path = str(root / "evolution.json")
    return cfg


class DisabledByDefaultTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.engine = ContextEngine.from_config(build(self.root, enabled=False))
        self.engine.index()

    def tearDown(self):
        self.tmp.cleanup()

    def test_snapshot_says_disabled_and_nothing_is_written(self):
        self.assertEqual(self.engine.evolution_snapshot()["enabled"], False)
        self.assertFalse((self.root / "evolution.json").exists())

    def test_feedback_and_promotion_are_refused(self):
        bundle = self.engine.assemble("budget marker")
        self.assertEqual(bundle.pack_id, "")
        with self.assertRaises(EvolutionDisabled):
            self.engine.record_feedback("pack", used=[])
        with self.assertRaises(EvolutionDisabled):
            self.engine.evolution_preview()
        with self.assertRaises(EvolutionDisabled):
            self.engine.evolution_promote()


class EnabledEvolutionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.engine = ContextEngine.from_config(build(self.root, enabled=True, min_samples=2))
        self.engine.index()

    def tearDown(self):
        self.tmp.cleanup()

    def feedback(self, used=None, rejected=None, signal="used"):
        bundle = self.engine.assemble("budget marker")
        self.assertTrue(bundle.pack_id)
        used = used if used is not None else [bundle.chunks[0].chunk.id]
        return self.engine.record_feedback(bundle.pack_id, used=used, rejected=rejected or [], signal=signal)

    def test_feedback_counts_and_preview_does_not_promote(self):
        self.feedback()
        self.feedback()
        preview = self.engine.evolution_preview()
        self.assertEqual(preview["samples"], 2)
        self.assertTrue(preview["ready"])
        self.assertEqual(self.engine.evolution_snapshot()["version"], 0)
        # Feedback is persisted so it survives a restart, but preview must not
        # promote: the stored state stays at version 0.
        stored = json.loads((self.root / "evolution.json").read_text(encoding="utf-8"))
        self.assertEqual(stored["state"]["version"], 0)

    def test_promote_versions_persists_and_moves_the_ranker(self):
        before = dict(self.engine.ranker.kind_weights)
        self.feedback()
        self.feedback()
        result = self.engine.evolution_promote()
        self.assertEqual(result["version"], 1)
        self.assertNotEqual(result["kind_weights"], before)
        self.assertTrue((self.root / "evolution.json").exists())
        self.assertEqual(self.engine.ranker.kind_weights["doc"], result["kind_weights"]["doc"])
        snapshot = self.engine.evolution_snapshot()
        self.assertEqual(snapshot["version"], 1)
        self.assertEqual(snapshot["history"][0]["version"], 0)

    def test_promote_before_min_samples_is_refused(self):
        self.feedback()
        with self.assertRaises(EvolutionError):
            self.engine.evolution_promote()

    def test_unknown_pack_is_rejected(self):
        with self.assertRaises(EvolutionError):
            self.engine.record_feedback("nope", used=[])

    def test_chunk_outside_pack_is_rejected(self):
        bundle = self.engine.assemble("budget marker")
        with self.assertRaises(EvolutionError):
            self.engine.record_feedback(bundle.pack_id, used=["ctx_missing"])

    def test_promoted_weights_reload_in_a_new_engine(self):
        self.feedback()
        self.feedback()
        promoted = self.engine.evolution_promote()
        again = ContextEngine.from_config(build(self.root, enabled=True, min_samples=2))
        self.assertEqual(again.evolution_snapshot()["version"], 1)
        self.assertEqual(again.ranker.kind_weights["doc"], promoted["kind_weights"]["doc"])


class EvolutionHttpTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.engine = ContextEngine.from_config(build(self.root, enabled=True, min_samples=1))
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

    def test_feedback_roundtrip_and_promote(self):
        status, assembled = self.request("POST", "/v1/assemble", {"query": "budget", "format": "json"})
        self.assertEqual(status, 200)
        pack_id = assembled["pack_id"]
        chunk_id = assembled["chunks"][0]["id"]

        status, payload = self.request(
            "POST", "/v1/feedback", {"pack_id": pack_id, "used_chunk_ids": [chunk_id]}
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["samples"], 1)

        status, payload = self.request("POST", "/v1/evolution/promote", {})
        self.assertEqual(status, 200)
        self.assertEqual(payload["version"], 1)

        status, payload = self.request("GET", "/v1/evolution")
        self.assertEqual(status, 200)
        self.assertEqual(payload["version"], 1)

    def test_feedback_without_pack_id_is_a_400(self):
        status, payload = self.request("POST", "/v1/feedback", {"used_chunk_ids": []})
        self.assertEqual(status, 400)

    def test_disabled_server_answers_409(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            engine = ContextEngine.from_config(build(root, enabled=False))
            engine.index()
            server = make_server(engine, host="127.0.0.1", port=0, token="s3cret")
            port = server.server_address[1]
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                body = json.dumps({"pack_id": "x"}).encode()
                conn.request(
                    "POST",
                    "/v1/feedback",
                    body=body,
                    headers={"Authorization": "Bearer s3cret", "Content-Type": "application/json"},
                )
                resp = conn.getresponse()
                payload = json.loads(resp.read().decode() or "{}")
                conn.close()
                self.assertEqual(resp.status, 409)
                self.assertEqual(payload["type"], "EvolutionDisabled")
            finally:
                server.shutdown()
                server.server_close()


class EvolutionConfigTest(unittest.TestCase):
    def test_toml_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "context-engine.toml"
            path.write_text(
                'name = "t"\n\n[evolution]\nenabled = true\nmin_samples = 7\nema_alpha = 0.3\n',
                encoding="utf-8",
            )
            cfg = load_config(path)
            self.assertTrue(cfg.evolution.enabled)
            self.assertEqual(cfg.evolution.min_samples, 7)
            rendered = cfg.to_toml()
            self.assertIn("[evolution]", rendered)
            self.assertIn("enabled = true", rendered)
            self.assertIn("min_samples = 7", rendered)


if __name__ == "__main__":
    unittest.main()
