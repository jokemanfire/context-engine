import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from context_engine.config import Config, SourceSpec
from context_engine.engine import ContextEngine
from context_engine.interfaces.http import MAX_BODY, make_server


class HttpApiTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        docs = Path(self.tmp.name) / "docs"
        docs.mkdir()
        (docs / "runbook.md").write_text("# 回滚\n\n先看日志，再回滚上一个镜像。\n", encoding="utf-8")
        config = Config(
            name="http-test",
            sources=[SourceSpec(type="files", path=str(docs), priority=0.8)],
        )
        self.engine = ContextEngine.from_config(config)
        self.engine.index()
        self.server = make_server(self.engine, host="127.0.0.1", port=0, token="s3cret")
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def request(self, method: str, path: str, body: dict | None = None, token: str | None = None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {}
        raw = None
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        if body is not None:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        connection.request(method, path, body=raw, headers=headers)
        response = connection.getresponse()
        payload = json.loads(response.read().decode("utf-8") or "{}")
        connection.close()
        return response.status, payload, dict(response.getheaders())

    def test_health_is_public_and_other_routes_need_the_bearer_token(self):
        status, payload, _ = self.request("GET", "/healthz")
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "ok")

        self.assertEqual(self.request("GET", "/v1/stats")[0], 401)
        self.assertEqual(self.request("GET", "/v1/stats", token="wrong")[0], 401)
        status, payload, _ = self.request("GET", "/v1/stats", token="s3cret")
        self.assertEqual(status, 200)
        self.assertIn("chunks", payload)

    def test_malformed_json_is_a_400(self):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        connection.request(
            "POST",
            "/v1/search",
            body=b"{not json",
            headers={"Authorization": "Bearer s3cret", "Content-Type": "application/json"},
        )
        response = connection.getresponse()
        payload = json.loads(response.read().decode("utf-8"))
        connection.close()
        self.assertEqual(response.status, 400)
        self.assertEqual(payload["type"], "BadRequest")

    def test_oversized_body_is_a_413_without_reading_it(self):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        connection.putrequest("POST", "/v1/assemble")
        connection.putheader("Authorization", "Bearer s3cret")
        connection.putheader("Content-Length", str(MAX_BODY + 1))
        connection.endheaders()
        response = connection.getresponse()
        payload = json.loads(response.read().decode("utf-8"))
        connection.close()
        self.assertEqual(response.status, 413)
        self.assertEqual(payload["type"], "PayloadTooLarge")

    def test_wrong_method_on_a_known_route_is_405(self):
        status, payload, _ = self.request("GET", "/v1/assemble", token="s3cret")
        self.assertEqual(status, 405)
        self.assertIn("POST", payload["allowed"])

    def test_invalid_limit_is_a_400(self):
        status, payload, _ = self.request(
            "POST", "/v1/search", body={"query": "回滚", "limit": "many"}, token="s3cret"
        )
        self.assertEqual(status, 400)
        self.assertIn("limit", payload["error"])

    def test_cors_headers_are_opt_in(self):
        _, _, headers = self.request("GET", "/healthz")
        self.assertNotIn("Access-Control-Allow-Origin", headers)

    def test_search_returns_chunks(self):
        status, payload, _ = self.request(
            "POST", "/v1/search", body={"query": "回滚", "limit": 3}, token="s3cret"
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["hits"])

    def test_chunk_listing_exposes_corpus_counts_and_filters(self):
        status, payload, _ = self.request("GET", "/v1/chunks?page_size=1", token="s3cret")
        self.assertEqual(status, 200)
        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["pages"], 1)
        self.assertEqual(payload["kind_counts"], {"doc": 1})
        self.assertEqual(payload["scope_counts"], {"global": 1})
        row = payload["chunks"][0]
        self.assertNotIn("content", row)
        self.assertIn("preview", row)
        self.assertGreater(row["content_chars"], 0)

        # Counts describe the whole corpus even when a filter selects nothing.
        status, payload, _ = self.request("GET", "/v1/chunks?kind=session", token="s3cret")
        self.assertEqual(status, 200)
        self.assertEqual(payload["total"], 0)
        self.assertEqual(payload["kind_counts"], {"doc": 1})
        self.assertEqual(payload["scope_counts"], {"global": 1})

        status, payload, _ = self.request(
            "GET", "/v1/chunks?kind=doc&scope=global&q=runbook", token="s3cret"
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["total"], 1)
        self.assertEqual(self.request("GET", "/v1/chunks?page_size=0", token="s3cret")[0], 400)

        status, detail, _ = self.request("GET", f"/v1/chunks/{row['id']}", token="s3cret")
        self.assertEqual(status, 200)
        self.assertEqual(detail["id"], row["id"])
        self.assertIn("回滚", detail["content"])

    def test_archive_endpoints_list_search_and_restore(self):
        self.assertEqual(self.request("GET", "/v1/archive", token="s3cret")[0], 404)
        self.engine.config.archive_dir = str(Path(self.tmp.name) / "archive")
        entry, created = self.engine.archive.put(
            "rollback runbook original",
            compressed="runbook summary",
            query="runbook",
            tags=("test",),
        )
        self.assertTrue(created)

        status, payload, _ = self.request("GET", "/v1/archive", token="s3cret")
        self.assertEqual(status, 200)
        self.assertEqual(payload["stats"]["entries"], 1)
        self.assertEqual(payload["entries"][0]["id"], entry.id)

        status, payload, _ = self.request("GET", "/v1/archive?q=rollback", token="s3cret")
        self.assertEqual(status, 200)
        self.assertEqual(len(payload["entries"]), 1)
        self.assertEqual(payload["entries"][0]["text"], "rollback runbook original")

        status, payload, _ = self.request("GET", f"/v1/archive/{entry.id}", token="s3cret")
        self.assertEqual(status, 200)
        self.assertEqual(payload["entry"]["id"], entry.id)
        self.assertEqual(payload["text"], "rollback runbook original")
        self.assertEqual(self.request("GET", "/v1/archive/missing", token="s3cret")[0], 404)

    def test_cache_report_is_memoized_and_inputs_are_range_checked(self):
        report = {
            "sessions": 2,
            "requests": 10,
            "cache_read_tokens": 100,
            "billed_prompt_tokens": 120,
            "hit_rate": 0.8,
            "prefix_breaks": 0,
            "top_sessions": [],
        }
        with patch("context_engine.session_stats.cache_report", return_value=report) as fake:
            status, first, _ = self.request("GET", "/v1/cache?days=3&limit=5", token="s3cret")
            self.assertEqual(status, 200)
            self.assertFalse(first["cached"])
            self.assertEqual(first["hit_rate"], 0.8)
            status, second, _ = self.request("GET", "/v1/cache?days=3&limit=5", token="s3cret")
            self.assertEqual(status, 200)
            self.assertTrue(second["cached"])
            self.assertEqual(fake.call_count, 1)
            self.assertEqual(self.request("GET", "/v1/cache?days=0", token="s3cret")[0], 400)


class CorsOriginTest(unittest.TestCase):
    def test_preflight_and_response_carry_the_configured_origin(self):
        with tempfile.TemporaryDirectory() as tmp:
            docs = Path(tmp) / "docs"
            docs.mkdir()
            (docs / "a.md").write_text("# a\n\nb\n", encoding="utf-8")
            engine = ContextEngine.from_config(
                Config(name="cors", sources=[SourceSpec(type="files", path=str(docs))])
            )
            engine.index()
            server = make_server(engine, host="127.0.0.1", port=0, allow_origin="https://console.example")
            port = server.server_address[1]
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                connection.request("OPTIONS", "/v1/assemble")
                response = connection.getresponse()
                headers = dict(response.getheaders())
                response.read()
                connection.close()
                self.assertEqual(response.status, 204)
                self.assertEqual(headers["Access-Control-Allow-Origin"], "https://console.example")
                self.assertIn("GET, POST, OPTIONS", headers["Access-Control-Allow-Methods"])
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
