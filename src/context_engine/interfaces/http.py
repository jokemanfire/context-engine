"""HTTP/JSON interface (stdlib only).

    ctxe serve --port 8787
    curl -s localhost:8787/v1/assemble -d '{"query":"rust commit style","budget":1200}'

Production knobs:

    ctxe serve --host 0.0.0.0 --token "$CTXE_TOKEN"   # bearer auth (env CTXE_TOKEN also read)
    ctxe serve --allow-origin https://console.example # CORS for a browser console
    ctxe serve --access-log                           # one line per request

Without `--token` every route is open, which is why the default bind is
loopback. Binding a non-loopback address without a token prints a warning.
"""

from __future__ import annotations

import hmac
import json
import os
import signal
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from ..distill.compress import load_student
from ..distill.dataset import auto_queries, build_records
from ..distill.evaluate import evaluate_compression
from ..engine import ContextEngine
from ..errors import ProtectionError
from ..evolution import EvolutionDisabled, EvolutionError

MAX_BODY = 2_000_000

#: Methods each route accepts. Anything else on a known path is a 405.
ROUTES: dict[str, frozenset[str]] = {
    "/healthz": frozenset({"GET"}),
    "/v1/health": frozenset({"GET"}),
    "/v1/stats": frozenset({"GET"}),
    "/v1/retrievers": frozenset({"GET"}),
    "/v1/sources": frozenset({"GET"}),
    "/v1/search": frozenset({"GET", "POST"}),
    "/v1/assemble": frozenset({"POST"}),
    "/v1/compress": frozenset({"POST"}),
    "/v1/reindex": frozenset({"POST"}),
    "/metrics": frozenset({"GET"}),
    "/v1/distill/dataset": frozenset({"POST"}),
    "/v1/feedback": frozenset({"POST"}),
    "/v1/evolution": frozenset({"GET"}),
    "/v1/evolution/preview": frozenset({"POST"}),
    "/v1/evolution/promote": frozenset({"POST"}),
}

#: Unauthenticated even when a token is configured: probes must not need secrets.
PUBLIC_PATHS = frozenset({"/healthz", "/v1/health"})


class BadRequest(Exception):
    """Caller error: the request is well-formed HTTP but unusable JSON/fields."""


class PayloadTooLarge(Exception):
    """Caller error: the declared or streamed body exceeds MAX_BODY."""


def _int(payload: dict, *names: str, default: int, minimum: int, maximum: int) -> int:
    """First present key as an in-range integer; anything else is a 400."""
    raw = next((payload[name] for name in names if payload.get(name) is not None), default)
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise BadRequest(f"{names[0]} must be an integer") from exc
    if value < minimum or value > maximum:
        raise BadRequest(f"{names[0]} must be between {minimum} and {maximum}")
    return value


class ContextAPI:
    def __init__(
        self,
        engine: ContextEngine,
        token: str | None = None,
        allow_origin: str | None = None,
        max_concurrent: int | None = None,
        max_body: int = MAX_BODY,
    ):
        self.engine = engine
        self.lock = threading.Lock()
        self.token = token or None
        self.allow_origin = allow_origin or None
        # Assembly and compression are CPU-bound; bound how many run at once so
        # a burst of clients queues as 429 instead of starving the process.
        self.slots = (
            threading.BoundedSemaphore(max(1, int(max_concurrent))) if max_concurrent else None
        )
        self.max_concurrent = int(max_concurrent) if max_concurrent else None
        self.max_body = int(max_body)
        # Counters for /metrics. Cheap enough to update on every request.
        self._metrics_lock = threading.Lock()
        self._requests = 0
        self._status_counts: dict[int, int] = {}
        self._duration_sum = 0.0
        self._inflight = 0

    def enter(self) -> None:
        with self._metrics_lock:
            self._inflight += 1

    def leave(self, status: int, seconds: float) -> None:
        with self._metrics_lock:
            self._inflight = max(0, self._inflight - 1)
            self._requests += 1
            self._status_counts[status] = self._status_counts.get(status, 0) + 1
            self._duration_sum += max(0.0, seconds)

    def metrics_text(self) -> str:
        with self._metrics_lock:
            requests = self._requests
            status_counts = dict(self._status_counts)
            duration_sum = self._duration_sum
            inflight = self._inflight
        lines = [
            "# TYPE ctxe_chunks gauge",
            f"ctxe_chunks {len(self.engine.chunks)}",
            "# TYPE ctxe_requests_total counter",
            f"ctxe_requests_total {requests}",
            "# TYPE ctxe_responses_total counter",
        ]
        lines.extend(
            f'ctxe_responses_total{{status="{status}"}} {count}'
            for status, count in sorted(status_counts.items())
        )
        lines.extend(
            [
                "# TYPE ctxe_request_duration_seconds_sum counter",
                f"ctxe_request_duration_seconds_sum {duration_sum:.6f}",
                "# TYPE ctxe_request_duration_seconds_count counter",
                f"ctxe_request_duration_seconds_count {requests}",
                "# TYPE ctxe_inflight gauge",
                f"ctxe_inflight {inflight}",
            ]
        )
        return "\n".join(lines) + "\n"

    def _busy(self) -> tuple[int, dict]:
        return 429, {
            "error": "too many concurrent requests",
            "type": "TooManyRequests",
            "max_concurrent": self.max_concurrent,
        }

    # -- auth -------------------------------------------------------------
    def authorize(self, path: str, headers) -> bool:
        """True when the request may proceed. `PUBLIC_PATHS` never need a token."""
        if self.token is None or path in PUBLIC_PATHS:
            return True
        presented = headers.get("Authorization") or ""
        prefix = "Bearer "
        if not presented.startswith(prefix):
            return False
        return hmac.compare_digest(presented[len(prefix) :], self.token)

    # -- routing ----------------------------------------------------------
    def dispatch(self, method: str, path: str, query: dict, body: dict) -> tuple[int, dict]:
        allowed = ROUTES.get(path)
        if allowed is not None and method not in allowed:
            return 405, {"error": "method not allowed", "path": path, "allowed": sorted(allowed)}
        if path in ("/healthz", "/v1/health"):
            return 200, {"status": "ok", "chunks": len(self.engine.chunks)}
        if path == "/metrics":
            return 200, {"text": self.metrics_text()}
        if path == "/v1/stats":
            return 200, self.engine.stats()
        if path == "/v1/retrievers":
            return 200, {
                "available": self.engine.available_retrievers(),
                "configured": self.engine.config.retrieval.to_dict(),
            }
        if path == "/v1/sources":
            rows = self.engine.sources_report()
            return 200, {
                "sources": rows,
                "by_class": {
                    c: [r for r in rows if r["class"] == c] for c in ("static", "dynamic")
                },
            }
        if path == "/v1/reindex":
            payload = body if method == "POST" else query
            classes = payload.get("class") or payload.get("classes") if isinstance(payload, dict) else None
            try:
                with self.lock:
                    report = self.engine.refresh(force=True, classes=classes)
            except ValueError as exc:
                raise BadRequest(str(exc)) from exc
            return 200, {"status": "reindexed", **report}
        if path == "/v1/search":
            payload = body if method == "POST" else query
            q = str(payload.get("q") or payload.get("query") or "")
            limit = _int(payload, "limit", "k", default=8, minimum=1, maximum=200)
            kinds = payload.get("kind") or payload.get("kinds")
            classes = payload.get("class") or payload.get("classes")
            try:
                hits = self.engine.search(
                    q,
                    limit=limit,
                    kinds=kinds,
                    scope=payload.get("scope"),
                    strategies=payload.get("strategies") or payload.get("strategy"),
                    classes=classes,
                )
            except ValueError as exc:
                raise BadRequest(str(exc)) from exc
            return 200, {"query": q, "hits": [h.to_dict() for h in hits]}
        if path == "/v1/assemble":
            if self.slots is not None and not self.slots.acquire(blocking=False):
                return self._busy()
            try:
                return self._assemble(body)
            finally:
                if self.slots is not None:
                    self.slots.release()
        if path == "/v1/compress":
            if self.slots is not None and not self.slots.acquire(blocking=False):
                return self._busy()
            try:
                return self._compress(body)
            finally:
                if self.slots is not None:
                    self.slots.release()
        if path == "/v1/distill/dataset":
            limit = _int(body, "limit", default=32, minimum=1, maximum=10_000)
            queries = body.get("queries") or auto_queries(self.engine, limit)
            teacher = load_student(str(body.get("teacher", "heuristic")))
            records = list(
                build_records(
                    self.engine,
                    queries,
                    teacher,
                    target_tokens=int(body.get("target_tokens", 320)),
                    limit=limit,
                )
            )
            return 200, {"records": records, "count": len(records)}
        if path == "/v1/evolution":
            return 200, self.engine.evolution_snapshot()
        if path in ("/v1/evolution/preview", "/v1/evolution/promote"):
            try:
                result = (
                    self.engine.evolution_preview()
                    if path.endswith("preview")
                    else self.engine.evolution_promote()
                )
            except EvolutionDisabled as exc:
                return 409, {"error": str(exc), "type": "EvolutionDisabled"}
            except EvolutionError as exc:
                return 409, {"error": str(exc), "type": "EvolutionError"}
            return 200, result
        if path == "/v1/feedback":
            pack_id = str(body.get("pack_id") or "")
            used = body.get("used_chunk_ids") or body.get("used") or []
            rejected = body.get("rejected_chunk_ids") or body.get("rejected") or []
            if not pack_id:
                raise BadRequest("pack_id is required")
            if not isinstance(used, list) or not isinstance(rejected, list):
                raise BadRequest("used_chunk_ids and rejected_chunk_ids must be arrays")
            try:
                result = self.engine.record_feedback(
                    pack_id,
                    used=[str(cid) for cid in used],
                    rejected=[str(cid) for cid in rejected],
                    signal=str(body.get("signal") or "used"),
                )
            except EvolutionDisabled as exc:
                return 409, {"error": str(exc), "type": "EvolutionDisabled"}
            except EvolutionError as exc:
                return 400, {"error": str(exc), "type": "EvolutionError"}
            return 200, result
        if path.startswith("/v1/chunks/"):
            cid = path.rsplit("/", 1)[-1]
            for chunk in self.engine.ensure_index():
                if chunk.id == cid:
                    return 200, chunk.to_dict()
            return 404, {"error": "chunk not found", "id": cid}
        return 404, {"error": "not found", "path": path}


    # -- CPU-bound handlers ----------------------------------------------
    def _assemble(self, body: dict) -> tuple[int, dict]:
        q = str(body.get("query") or "")
        try:
            bundle = self.engine.assemble(
                q,
                budget_tokens=(
                    _int(body, "budget", "budget_tokens", default=800, minimum=1, maximum=1_000_000)
                    if (body.get("budget") is not None or body.get("budget_tokens") is not None)
                    else None
                ),
                kinds=body.get("kinds") or body.get("kind"),
                scope=body.get("scope"),
                available_tools=body.get("available_tools"),
                strategies=body.get("strategies"),
                classes=body.get("classes") or body.get("class"),
            )
        except ValueError as exc:
            raise BadRequest(str(exc)) from exc
        fmt = body.get("format", "text")
        if fmt == "json":
            return 200, bundle.to_dict()
        if fmt == "messages":
            return 200, {"messages": bundle.to_messages(), "used_tokens": bundle.used_tokens}
        return 200, {
            "text": bundle.render(),
            "used_tokens": bundle.used_tokens,
            "budget_tokens": bundle.budget_tokens,
            "chunks": len(bundle.chunks),
            "by_class": bundle.by_class,
        }

    def _compress(self, body: dict) -> tuple[int, dict]:
        text = body.get("text")
        if not text:
            text = self.engine.assemble(
                str(body.get("query", "")),
                budget_tokens=body.get("budget"),
                available_tools=body.get("available_tools"),
            ).render()
        student = load_student(str(body.get("model", "heuristic")))
        max_tokens = _int(body, "max_tokens", default=400, minimum=1, maximum=1_000_000)
        compressed = student.compress(str(text), max_tokens)
        return 200, {"text": compressed, "metrics": evaluate_compression(str(text), compressed)}


def make_handler(api: ContextAPI, access_log: bool = False):
    class Handler(BaseHTTPRequestHandler):
        server_version = "ContextEngine/0.1"
        # Keep-alive for well-behaved clients, but never hold a worker thread
        # forever on an idle or slow-reading connection (slowloris).
        protocol_version = "HTTP/1.1"
        timeout = 30

        # -- plumbing -----------------------------------------------------
        def _send(self, status: int, payload: dict) -> None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            if api.allow_origin is not None:
                self.send_header("Access-Control-Allow-Origin", api.allow_origin)
            if status == 429:
                self.send_header("Retry-After", "1")
            self.end_headers()
            self.wfile.write(data)

        def _send_text(self, text: str) -> None:
            data = text.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            if api.allow_origin is not None:
                self.send_header("Access-Control-Allow-Origin", api.allow_origin)
            self.end_headers()
            self.wfile.write(data)

        def _body(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            if length > api.max_body:
                raise PayloadTooLarge(f"body exceeds {api.max_body} bytes")
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                raise BadRequest("body must be a JSON object") from exc
            if not isinstance(parsed, dict):
                raise BadRequest("body must be a JSON object")
            return parsed

        def _authorized(self, path: str) -> bool:
            return api.authorize(path, self.headers)

        def _reject_unauthenticated(self) -> None:
            data = json.dumps({"error": "unauthorized"}).encode("utf-8")
            self.send_response(401)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("WWW-Authenticate", 'Bearer realm="context-engine"')
            self.end_headers()
            self.wfile.write(data)

        # -- methods ------------------------------------------------------
        def do_OPTIONS(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if not self._authorized(parsed.path):
                self._reject_unauthenticated()
                return
            self.send_response(204)
            if api.allow_origin is not None:
                self.send_header("Access-Control-Allow-Origin", api.allow_origin)
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
                self.send_header("Access-Control-Max-Age", "600")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:  # noqa: N802
            self._handle("GET")

        def do_POST(self) -> None:  # noqa: N802
            self._handle("POST")

        def _handle(self, method: str) -> None:
            parsed = urlparse(self.path)
            query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
            api.enter()
            started = time.perf_counter()
            status = 500
            try:
                self._dispatch(method, parsed, query)
                status = self._last_status
            finally:
                api.leave(status, time.perf_counter() - started)

        def _dispatch(self, method: str, parsed, query: dict) -> None:
            self._last_status = 500
            if not self._authorized(parsed.path):
                self._reject_unauthenticated()
                self._log(401, method, parsed.path)
                self._last_status = 401
                return
            try:
                body = self._body() if method == "POST" else {}
                status, payload = api.dispatch(method, parsed.path, query, body)
            except PayloadTooLarge as exc:
                status, payload = 413, {"error": str(exc), "type": "PayloadTooLarge"}
            except BadRequest as exc:
                status, payload = 400, {"error": str(exc), "type": "BadRequest"}
            except ProtectionError as exc:
                status, payload = 409, {"error": str(exc), "type": "ProtectionError"}
            except Exception as exc:  # pragma: no cover - defensive
                status, payload = 500, {"error": str(exc)}
            if parsed.path == "/metrics" and status == 200:
                self._send_text(str(payload.get("text", "")))
            else:
                self._send(status, payload)
            self._last_status = status
            self._log(status, method, parsed.path)

        def _log(self, status: int, method: str, path: str) -> None:
            if not access_log:
                return
            print(
                f"{self.address_string()} {method} {path} {status}",
                file=sys.stderr,
                flush=True,
            )

        def log_message(self, fmt: str, *args) -> None:  # quiet unless --access-log
            return

    return Handler


def make_server(
    engine: ContextEngine,
    host: str = "127.0.0.1",
    port: int = 8787,
    token: str | None = None,
    allow_origin: str | None = None,
    access_log: bool = False,
    max_concurrent: int | None = None,
    max_body: int = MAX_BODY,
) -> ThreadingHTTPServer:
    api = ContextAPI(
        engine,
        token=token,
        allow_origin=allow_origin,
        max_concurrent=max_concurrent,
        max_body=max_body,
    )
    server = ThreadingHTTPServer((host, port), make_handler(api, access_log=access_log))
    server.daemon_threads = True
    return server


def _is_loopback(host: str) -> bool:
    return host in ("127.0.0.1", "::1", "localhost")


def serve(
    engine: ContextEngine,
    host: str = "127.0.0.1",
    port: int = 8787,
    token: str | None = None,
    allow_origin: str | None = None,
    access_log: bool = False,
    max_concurrent: int | None = None,
    max_body: int = MAX_BODY,
) -> None:
    token = token or os.environ.get("CTXE_TOKEN") or None
    max_concurrent = max_concurrent or max(1, os.cpu_count() or 1)
    engine.ensure_index()
    server = make_server(
        engine,
        host=host,
        port=port,
        token=token,
        allow_origin=allow_origin,
        access_log=access_log,
        max_concurrent=max_concurrent,
        max_body=max_body,
    )
    auth = "bearer token required" if token else "no auth (open)"
    print(
        f"context-engine http listening on http://{host}:{port} "
        f"({len(engine.chunks)} chunks, {auth}, max {max_concurrent} concurrent)",
        flush=True,
    )
    if token is None and not _is_loopback(host):
        print(
            "WARNING: binding a non-loopback address without --token exposes every route",
            file=sys.stderr,
            flush=True,
        )
    # Containers stop processes with SIGTERM: drain instead of dropping requests.
    def _graceful(signum: int, _frame) -> None:
        print(f"context-engine: received signal {signum}, shutting down", file=sys.stderr, flush=True)
        threading.Thread(target=server.shutdown, daemon=True).start()

    for received in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(received, _graceful)
        except ValueError:  # not the main thread
            pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
