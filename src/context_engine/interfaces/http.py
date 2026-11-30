"""HTTP/JSON interface (stdlib only).

    ctxe serve --port 8787
    curl -s localhost:8787/v1/assemble -d '{"query":"rust commit style","budget":1200}'
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from ..engine import ContextEngine
from ..distill.compress import load_student
from ..distill.dataset import auto_queries, build_records
from ..distill.evaluate import evaluate_compression
from ..errors import ProtectionError

MAX_BODY = 2_000_000


class ContextAPI:
    def __init__(self, engine: ContextEngine):
        self.engine = engine
        self.lock = threading.Lock()

    def dispatch(self, method: str, path: str, query: dict, body: dict):
        if path in ("/healthz", "/v1/health"):
            return 200, {"status": "ok", "chunks": len(self.engine.chunks)}
        if path == "/v1/stats":
            return 200, self.engine.stats()
        if path == "/v1/retrievers":
            return 200, {
                "available": self.engine.available_retrievers(),
                "configured": self.engine.config.retrieval.to_dict(),
            }
        if path == "/v1/sources":
            return 200, {"sources": [s.to_dict() for s in self.engine.sources]}
        if path == "/v1/reindex" and method == "POST":
            with self.lock:
                chunks = self.engine.index()
            return 200, {"status": "reindexed", "chunks": len(chunks)}
        if path == "/v1/search":
            payload = body if method == "POST" else query
            q = str(payload.get("q") or payload.get("query") or "")
            limit = int(payload.get("limit", payload.get("k", 8)))
            kinds = payload.get("kind") or payload.get("kinds")
            hits = self.engine.search(
                q,
                limit=limit,
                kinds=kinds,
                scope=payload.get("scope"),
                strategies=payload.get("strategies") or payload.get("strategy"),
            )
            return 200, {"query": q, "hits": [h.to_dict() for h in hits]}
        if path == "/v1/assemble" and method == "POST":
            q = str(body.get("query") or "")
            bundle = self.engine.assemble(
                q,
                budget_tokens=body.get("budget") or body.get("budget_tokens"),
                kinds=body.get("kinds") or body.get("kind"),
                scope=body.get("scope"),
                available_tools=body.get("available_tools"),
                strategies=body.get("strategies"),
            )
            fmt = body.get("format", "text")
            if fmt == "json":
                return 200, bundle.to_dict()
            if fmt == "messages":
                return 200, {"messages": bundle.to_messages(), "used_tokens": bundle.used_tokens}
            return 200, {"text": bundle.render(), "used_tokens": bundle.used_tokens,
                         "budget_tokens": bundle.budget_tokens, "chunks": len(bundle.chunks)}
        if path == "/v1/compress" and method == "POST":
            text = body.get("text")
            if not text:
                text = self.engine.assemble(
                    str(body.get("query", "")),
                    budget_tokens=body.get("budget"),
                    available_tools=body.get("available_tools"),
                ).render()
            student = load_student(str(body.get("model", "heuristic")))
            compressed = student.compress(str(text), int(body.get("max_tokens", 400)))
            return 200, {"text": compressed, "metrics": evaluate_compression(str(text), compressed)}
        if path == "/v1/distill/dataset" and method == "POST":
            queries = body.get("queries") or auto_queries(self.engine, int(body.get("limit", 32)))
            teacher = load_student(str(body.get("teacher", "heuristic")))
            records = list(build_records(
                self.engine, queries, teacher,
                target_tokens=int(body.get("target_tokens", 320)),
                limit=int(body.get("limit", 32)),
            ))
            return 200, {"records": records, "count": len(records)}
        if path.startswith("/v1/chunks/"):
            cid = path.rsplit("/", 1)[-1]
            for chunk in self.engine.ensure_index():
                if chunk.id == cid:
                    return 200, chunk.to_dict()
            return 404, {"error": "chunk not found", "id": cid}
        return 404, {"error": "not found", "path": path}


def make_handler(api: ContextAPI):
    class Handler(BaseHTTPRequestHandler):
        server_version = "ContextEngine/0.1"

        def _send(self, status: int, payload: dict) -> None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(data)

        def _body(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            raw = self.rfile.read(min(length, MAX_BODY))
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError):
                return {}
            return parsed if isinstance(parsed, dict) else {}

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
            try:
                status, payload = api.dispatch("GET", parsed.path, query, {})
            except Exception as exc:  # pragma: no cover - defensive
                status, payload = 500, {"error": str(exc)}
            self._send(status, payload)

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            body = self._body()
            try:
                status, payload = api.dispatch("POST", parsed.path, {}, body)
            except ProtectionError as exc:
                status, payload = 409, {"error": str(exc), "type": "ProtectionError"}
            except Exception as exc:
                status, payload = 500, {"error": str(exc)}
            self._send(status, payload)

        def log_message(self, fmt: str, *args) -> None:  # quiet by default
            return

    return Handler


def make_server(engine: ContextEngine, host: str = "127.0.0.1", port: int = 8787) -> ThreadingHTTPServer:
    api = ContextAPI(engine)
    return ThreadingHTTPServer((host, port), make_handler(api))


def serve(engine: ContextEngine, host: str = "127.0.0.1", port: int = 8787) -> None:
    engine.ensure_index()
    server = make_server(engine, host, port)
    print(f"context-engine http listening on http://{host}:{port} ({len(engine.chunks)} chunks)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
