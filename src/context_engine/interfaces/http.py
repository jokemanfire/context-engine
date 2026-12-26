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
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from ..distill.compress import load_student
from ..distill.dataset import auto_queries, build_records
from ..distill.evaluate import evaluate_compression
from ..engine import ContextEngine
from ..errors import ProtectionError

MAX_BODY = 2_000_000

#: Methods each route accepts. Anything else on a known path is a 405.
ROUTES: dict[str, frozenset[str]] = {
    "/healthz": frozenset({"GET"}),
    "/v1/health": frozenset({"GET"}),
    "/v1/stats": frozenset({"GET"}),
    "/v1/retrievers": frozenset({"GET"}),
    "/v1/sources": frozenset({"GET"}),
    "/v1/chunks": frozenset({"GET"}),
    "/v1/archive": frozenset({"GET"}),
    "/v1/cache": frozenset({"GET"}),
    "/v1/search": frozenset({"GET", "POST"}),
    "/v1/assemble": frozenset({"POST"}),
    "/v1/compress": frozenset({"POST"}),
    "/v1/reindex": frozenset({"POST"}),
    "/v1/distill/dataset": frozenset({"POST"}),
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


def _float(payload: dict, *names: str, default: float, minimum: float, maximum: float) -> float:
    """First present key as an in-range float; anything else is a 400."""
    raw = next((payload[name] for name in names if payload.get(name) is not None), default)
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise BadRequest(f"{names[0]} must be a number") from exc
    if value < minimum or value > maximum:
        raise BadRequest(f"{names[0]} must be between {minimum} and {maximum}")
    return value


def _kinds(raw) -> list[str] | None:
    """Normalize kind/kinds from a query string or JSON body."""
    if raw is None or raw == "":
        return None
    if isinstance(raw, str):
        items = [part.strip() for part in raw.split(",") if part.strip()]
    elif isinstance(raw, (list, tuple, set)):
        items = [str(part).strip() for part in raw if str(part).strip()]
    else:
        return None
    return items or None


def _preview(text: str, limit: int = 280) -> str:
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= limit else flat[:limit].rstrip() + "…"


def _chunk_summary(chunk) -> dict:
    """List-view projection of a chunk: metadata plus a short preview, no full content."""
    data = chunk.to_dict()
    data.pop("content", None)
    data["preview"] = _preview(chunk.content)
    data["content_chars"] = len(chunk.content)
    return data


class ContextAPI:
    def __init__(
        self,
        engine: ContextEngine,
        token: str | None = None,
        allow_origin: str | None = None,
    ):
        self.engine = engine
        self.lock = threading.Lock()
        self.token = token or None
        self.allow_origin = allow_origin or None
        # cache_report() decompresses every DSH session log, so memoize it.
        self._cache_report_lock = threading.Lock()
        self._cache_reports: dict[tuple[float, int], tuple[float, dict]] = {}
        self._cache_report_ttl = 300.0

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
        if path == "/v1/stats":
            return 200, self.engine.stats()
        if path == "/v1/retrievers":
            return 200, {
                "available": self.engine.available_retrievers(),
                "configured": self.engine.config.retrieval.to_dict(),
            }
        if path == "/v1/sources":
            return 200, {"sources": [s.to_dict() for s in self.engine.sources]}
        if path == "/v1/chunks":
            chunks = self.engine.ensure_index()
            term = str(query.get("q") or "").strip().lower()
            kinds = _kinds(query.get("kind") or query.get("kinds"))
            scope = query.get("scope") or None
            page = _int(query, "page", default=1, minimum=1, maximum=1_000_000)
            page_size = _int(query, "page_size", "limit", default=50, minimum=1, maximum=200)
            selected = []
            counts: dict[str, int] = {}
            scope_counts: dict[str, int] = {}
            for chunk in chunks:
                # Counts describe the whole corpus so the UI filters can show
                # every available option, independent of the active filters.
                counts[chunk.kind.value] = counts.get(chunk.kind.value, 0) + 1
                scope_counts[chunk.scope] = scope_counts.get(chunk.scope, 0) + 1
                if kinds and chunk.kind.value not in kinds:
                    continue
                if scope and chunk.scope != scope:
                    continue
                if term:
                    haystack = " ".join(
                        (
                            chunk.title,
                            chunk.content,
                            chunk.provenance.source,
                            chunk.provenance.path or "",
                            " ".join(chunk.tags),
                        )
                    ).lower()
                    if term not in haystack:
                        continue
                selected.append(chunk)
            total = len(selected)
            start = (page - 1) * page_size
            rows = [_chunk_summary(c) for c in selected[start : start + page_size]]
            return 200, {
                "total": total,
                "page": page,
                "page_size": page_size,
                "pages": max(1, (total + page_size - 1) // page_size),
                "kind_counts": dict(sorted(counts.items())),
                "scope_counts": dict(sorted(scope_counts.items())),
                "chunks": rows,
            }
        if path == "/v1/archive":
            archive = self.engine.archive
            if archive is None:
                return 404, {"error": "archive is not configured"}
            limit = _int(query, "limit", default=20, minimum=1, maximum=100)
            term = str(query.get("q") or "").strip()
            stats = archive.stats()
            if term:
                return 200, {
                    "stats": stats,
                    "query": term,
                    "entries": self.engine.archive_search(term, limit=limit),
                }
            entries = [entry.to_dict() for entry in archive.entries()[:limit]]
            return 200, {"stats": stats, "query": "", "entries": entries}
        if path.startswith("/v1/archive/"):
            archive = self.engine.archive
            if archive is None:
                return 404, {"error": "archive is not configured"}
            entry_id = path.rsplit("/", 1)[-1]
            entry = archive.get(entry_id)
            if entry is None:
                return 404, {"error": "archive entry not found", "id": entry_id}
            return 200, {"entry": entry.to_dict(), "text": archive.text(entry_id)}
        if path == "/v1/cache":
            from ..session_stats import cache_report

            days = _float(query, "days", default=14.0, minimum=0.01, maximum=3650.0)
            limit = _int(query, "limit", default=10, minimum=1, maximum=100)
            key = (days, limit)
            now = time.time()
            with self._cache_report_lock:
                cached = self._cache_reports.get(key)
                if cached is not None and now - cached[0] < self._cache_report_ttl:
                    report = cached[1]
                    age = now - cached[0]
                    cached_flag = True
                else:
                    cached = None
            if cached is None:
                report = cache_report(Path.home() / ".dsh", days=days, limit=limit)
                with self._cache_report_lock:
                    self._cache_reports[key] = (time.time(), report)
                age = 0.0
                cached_flag = False
            return 200, {"days": days, "limit": limit, "cached": cached_flag, "age_seconds": round(age, 1), **report}
        if path == "/v1/reindex":
            with self.lock:
                report = self.engine.refresh(force=True)
            return 200, {"status": "reindexed", **report}
        if path == "/v1/search":
            payload = body if method == "POST" else query
            q = str(payload.get("q") or payload.get("query") or "")
            limit = _int(payload, "limit", "k", default=8, minimum=1, maximum=200)
            kinds = payload.get("kind") or payload.get("kinds")
            hits = self.engine.search(
                q,
                limit=limit,
                kinds=kinds,
                scope=payload.get("scope"),
                strategies=payload.get("strategies") or payload.get("strategy"),
            )
            return 200, {"query": q, "hits": [h.to_dict() for h in hits]}
        if path == "/v1/assemble":
            q = str(body.get("query") or "")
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
            )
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
            }
        if path == "/v1/compress":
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
        if path.startswith("/v1/chunks/"):
            cid = path.rsplit("/", 1)[-1]
            for chunk in self.engine.ensure_index():
                if chunk.id == cid:
                    return 200, chunk.to_dict()
            return 404, {"error": "chunk not found", "id": cid}
        return 404, {"error": "not found", "path": path}


def make_handler(api: ContextAPI, access_log: bool = False):
    class Handler(BaseHTTPRequestHandler):
        server_version = "ContextEngine/0.1"

        # -- plumbing -----------------------------------------------------
        def _send(self, status: int, payload: dict) -> None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            if api.allow_origin is not None:
                self.send_header("Access-Control-Allow-Origin", api.allow_origin)
            self.end_headers()
            self.wfile.write(data)

        def _body(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY:
                raise PayloadTooLarge(f"body exceeds {MAX_BODY} bytes")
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
            if not self._authorized(parsed.path):
                self._reject_unauthenticated()
                self._log(401, method, parsed.path)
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
            self._send(status, payload)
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
) -> ThreadingHTTPServer:
    api = ContextAPI(engine, token=token, allow_origin=allow_origin)
    return ThreadingHTTPServer((host, port), make_handler(api, access_log=access_log))


def _is_loopback(host: str) -> bool:
    return host in ("127.0.0.1", "::1", "localhost")


def serve(
    engine: ContextEngine,
    host: str = "127.0.0.1",
    port: int = 8787,
    token: str | None = None,
    allow_origin: str | None = None,
    access_log: bool = False,
) -> None:
    token = token or os.environ.get("CTXE_TOKEN") or None
    engine.ensure_index()
    server = make_server(
        engine,
        host=host,
        port=port,
        token=token,
        allow_origin=allow_origin,
        access_log=access_log,
    )
    auth = "bearer token required" if token else "no auth (open)"
    print(
        f"context-engine http listening on http://{host}:{port} "
        f"({len(engine.chunks)} chunks, {auth})",
        flush=True,
    )
    if token is None and not _is_loopback(host):
        print(
            "WARNING: binding a non-loopback address without --token exposes every route",
            file=sys.stderr,
            flush=True,
        )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
