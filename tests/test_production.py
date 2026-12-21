import http.client
import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from context_engine.config import Config, SourceSpec
from context_engine.engine import ContextEngine
from context_engine.interfaces.http import make_server
from context_engine.interfaces.mcp import McpServer


def engine_for(tmp: str) -> ContextEngine:
    docs = Path(tmp) / "docs"
    docs.mkdir()
    (docs / "a.md").write_text("# 部署\n\n先看日志。\n", encoding="utf-8")
    engine = ContextEngine.from_config(
        Config(name="prod", sources=[SourceSpec(type="files", path=str(docs))])
    )
    engine.index()
    return engine


class BodyLimitTest(unittest.TestCase):
    def test_max_body_answers_413_without_reading_the_body(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = make_server(engine_for(tmp), host="127.0.0.1", port=0, max_body=64)
            port = server.server_address[1]
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                connection.putrequest("POST", "/v1/assemble")
                connection.putheader("Content-Length", "128")
                connection.endheaders()
                response = connection.getresponse()
                payload = json.loads(response.read().decode("utf-8"))
                connection.close()
                self.assertEqual(response.status, 413)
                self.assertEqual(payload["type"], "PayloadTooLarge")
            finally:
                server.shutdown()
                server.server_close()


class FirstIndexRaceTest(unittest.TestCase):
    def test_concurrent_first_requests_scan_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            docs = Path(tmp) / "docs"
            docs.mkdir()
            (docs / "a.md").write_text("# a\n\nb\n", encoding="utf-8")
            engine = ContextEngine.from_config(
                Config(name="race", sources=[SourceSpec(type="files", path=str(docs))])
            )
            original = engine.index
            calls = []

            def counted():
                calls.append(1)
                return original()

            engine.index = counted  # type: ignore[method-assign]
            barrier = threading.Barrier(8)
            errors: list[BaseException] = []

            def worker() -> None:
                try:
                    barrier.wait(5)
                    engine.ensure_index()
                except BaseException as exc:  # pragma: no cover - surfaced below
                    errors.append(exc)

            threads = [threading.Thread(target=worker) for _ in range(8)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(10)
            self.assertEqual(errors, [])
            self.assertEqual(len(calls), 1, "the sources must be scanned exactly once")


class McpLineLimitTest(unittest.TestCase):
    def test_an_oversized_line_is_refused_and_the_stream_continues(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = engine_for(tmp)
            out = io.StringIO()
            oversized = b'{"jsonrpc":"2.0","id":9,"method":"ping","params":{"pad":"' + b"x" * 200 + b'"}}\n'
            payload = b'{"jsonrpc":"2.0","id":1,"method":"ping"}\n'
            stream = io.BytesIO(oversized + payload)
            stream.buffer = stream  # type: ignore[attr-defined]
            server = McpServer(engine, out=out, max_line=64, stream=stream)
            server.serve()
            replies = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
            self.assertEqual(replies[0]["error"]["code"], -32600)
            self.assertEqual(replies[0]["error"]["message"], "request too large")
            self.assertEqual(replies[1]["id"], 1)
            self.assertIn("result", replies[1])


class MetricsTest(unittest.TestCase):
    def test_metrics_counts_requests_and_exposes_chunks(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = make_server(engine_for(tmp), host="127.0.0.1", port=0, token="t")
            port = server.server_address[1]
            threading.Thread(target=server.serve_forever, daemon=True).start()

            def call(method: str, path: str, token: str | None = None):
                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                headers = {"Authorization": f"Bearer {token}"} if token else {}
                connection.request(method, path, headers=headers)
                response = connection.getresponse()
                body = response.read().decode("utf-8")
                connection.close()
                return response.status, body

            try:
                self.assertEqual(call("GET", "/healthz")[0], 200)
                self.assertEqual(call("GET", "/v1/stats", token="t")[0], 200)
                self.assertEqual(call("GET", "/v1/stats")[0], 401)

                status, body = call("GET", "/metrics", token="t")
                self.assertEqual(status, 200)
                self.assertIn("ctxe_chunks 1", body)
                self.assertIn("ctxe_requests_total 3", body)
                self.assertIn('ctxe_responses_total{status="401"} 1', body)
                # The metrics request itself is still in flight while it renders.
                self.assertIn("ctxe_inflight 1", body)
            finally:
                server.shutdown()
                server.server_close()


class ServeLifecycleTest(unittest.TestCase):
    def test_sigterm_drains_the_server(self):
        import signal
        import subprocess
        import sys
        import time

        with tempfile.TemporaryDirectory() as tmp:
            docs = Path(tmp) / "docs"
            docs.mkdir()
            (docs / "a.md").write_text("# a\n\nb\n", encoding="utf-8")
            config = Path(tmp) / "context-engine.toml"
            config.write_text(
                f'name = "lifecycle"\n\n[[sources]]\ntype = "files"\npath = ["{docs}"]\n',
                encoding="utf-8",
            )
            env = {"PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"), "PATH": "/usr/bin:/bin"}
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "context_engine.interfaces.cli",
                    "-c",
                    str(config),
                    "serve",
                    "--port",
                    "0",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
                text=True,
            )
            try:
                line = process.stdout.readline()
                self.assertIn("context-engine http listening", line)
                process.send_signal(signal.SIGTERM)
                stderr = process.communicate(timeout=15)[1]
                self.assertIn("shutting down", stderr)
                self.assertEqual(process.returncode, 0)
            finally:
                if process.poll() is None:
                    process.kill()


if __name__ == "__main__":
    unittest.main()
