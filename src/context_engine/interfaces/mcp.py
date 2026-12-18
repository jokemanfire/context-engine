"""MCP (stdio, JSON-RPC 2.0) interface.

Tools: context_search, context_assemble, context_compress, context_stats, context_sources, context_feedback.
Wire it into any MCP host:

    {"mcpServers": {"context-engine": {"command": "ctxe", "args": ["mcp", "-c", "context-engine.toml"]}}}
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from ..engine import ContextEngine
from ..distill.compress import load_student
from ..distill.evaluate import evaluate_compression

PROTOCOL_VERSION = "2024-11-05"

#: A single JSON-RPC line larger than this is refused instead of buffered.
DEFAULT_MAX_LINE = 8 * 1024 * 1024

TOOLS = [
    {
        "name": "context_search",
        "description": "Search unified context (memory, skills, session, docs) and return ranked chunks with provenance.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "limit": {"type": "integer", "default": 8},
                "kinds": {"type": "array", "items": {"type": "string"}},
                "strategies": {"type": "array", "items": {"type": "string"}},
                "min_score": {"type": "number", "default": 0.0},
                "classes": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["static", "dynamic"]},
                    "description": "Restrict to static (operator-edited) or dynamic (runtime-changing) inputs.",
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "context_assemble",
        "description": "Assemble a token-budgeted context pack for a query, deduplicated across sources.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "budget_tokens": {"type": "integer"},
                "kinds": {"type": "array", "items": {"type": "string"}},
                "available_tools": {"type": "array", "items": {"type": "string"}},
                "strategies": {"type": "array", "items": {"type": "string"}},
                "min_score": {"type": "number", "default": 0.0},
                "classes": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["static", "dynamic"]},
                    "description": "Restrict to static (operator-edited) or dynamic (runtime-changing) inputs.",
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "context_compress",
        "description": "Compress a pack (or an assembled query) with a distilled context model or the extractive baseline.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "text": {"type": "string"},
                "max_tokens": {"type": "integer", "default": 400},
                "model": {"type": "string", "default": "", "description": "heuristic | llm | command | checkpoint; empty uses the configured backend"},
                "available_tools": {"type": "array", "items": {"type": "string"}},
            },
        },
    },
    {
        "name": "context_decompress",
        "description": "Restore the verbatim original of a compressed context entry by its archive id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "archive_id": {"type": "string"},
                "max_chars": {"type": "integer", "default": 0},
            },
            "required": ["archive_id"],
        },
    },
    {
        "name": "context_archive_search",
        "description": "Search the originals kept by earlier compressions (content that was compressed away is not lost).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "limit": {"type": "integer", "default": 5},
            },
            "required": ["query"],
        },
    },
    {
        "name": "context_cache_report",
        "description": "Provider-reported prompt-cache hit rate from DSH session logs (prefix-cache friendliness, prefix breaks).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "days": {"type": "number", "default": 7},
                "limit": {"type": "integer", "default": 10},
            },
        },
    },
    {
        "name": "context_stats",
        "description": "Index statistics: chunk counts and tokens by kind and by source class (static/dynamic).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "context_feedback",
        "description": (
            "Report which chunks of an assembled pack were used, cited, edited, or rejected. "
            "Only recorded when the operator enabled [evolution] in the config; used to learn "
            "per-kind ranking weights, never to rewrite memory or skills."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "pack_id": {"type": "string"},
                "used_chunk_ids": {"type": "array", "items": {"type": "string"}},
                "rejected_chunk_ids": {"type": "array", "items": {"type": "string"}},
                "signal": {
                    "type": "string",
                    "enum": ["used", "cited", "edited", "rejected"],
                    "default": "used",
                },
            },
            "required": ["pack_id"],
        },
    },
    {
        "name": "context_sources",
        "description": (
            "List configured input sources with their class (static = only changes when an operator "
            "edits it, dynamic = changes while the engine runs), indexed chunks, and tokens."
        ),
        "inputSchema": {"type": "object", "properties": {}},
    },
]


class McpServer:
    def __init__(
        self,
        engine: ContextEngine,
        out=None,
        max_line: int = DEFAULT_MAX_LINE,
        stream=None,
    ):
        self.engine = engine
        self.out = out or sys.stdout
        self.max_line = int(max_line)
        self.stream = stream

    def _reply(self, msg_id: Any, result: Any) -> None:
        self.out.write(json.dumps({"jsonrpc": "2.0", "id": msg_id, "result": result}, ensure_ascii=False) + "\n")
        self.out.flush()

    def _error(self, msg_id: Any, code: int, message: str) -> None:
        self.out.write(json.dumps({"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}, ensure_ascii=False) + "\n")
        self.out.flush()

    def handle(self, message: dict) -> None:
        method = message.get("method")
        msg_id = message.get("id")
        params = message.get("params") or {}
        if method == "initialize":
            self._reply(msg_id, {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "context-engine", "version": "0.1.0"},
            })
            return
        if method in ("notifications/initialized", "notifications/cancelled"):
            return
        if method == "ping":
            self._reply(msg_id, {})
            return
        if method == "tools/list":
            self._reply(msg_id, {"tools": TOOLS})
            return
        if method == "tools/call":
            name = params.get("name")
            args = params.get("arguments") or {}
            try:
                text = self._call(name, args)
                self._reply(msg_id, {"content": [{"type": "text", "text": text}], "isError": False})
            except Exception as exc:
                self._reply(msg_id, {"content": [{"type": "text", "text": f"error: {exc}"}], "isError": True})
            return
        self._error(msg_id, -32601, f"method not found: {method}")

    def _call(self, name: str, args: dict) -> str:
        if name == "context_search":
            hits = self.engine.search(
                str(args.get("query", "")),
                limit=int(args.get("limit", 8)),
                kinds=args.get("kinds"),
                strategies=args.get("strategies"),
                min_score=float(args.get("min_score") or 0.0),
                classes=args.get("classes"),
            )
            return json.dumps([h.to_dict() for h in hits], ensure_ascii=False, indent=1)
        if name == "context_assemble":
            bundle = self.engine.assemble(
                str(args.get("query", "")),
                budget_tokens=args.get("budget_tokens"),
                kinds=args.get("kinds"),
                available_tools=args.get("available_tools"),
                strategies=args.get("strategies"),
                min_score=float(args.get("min_score") or 0.0),
                classes=args.get("classes"),
            )
            return bundle.render()
        if name == "context_compress":
            text = args.get("text") or self.engine.assemble(
                str(args.get("query", "")),
                budget_tokens=args.get("budget_tokens"),
                available_tools=args.get("available_tools"),
            ).render()
            result = self.engine.compress(
                str(text),
                max_tokens=int(args.get("max_tokens", 400)),
                model=str(args.get("model") or "") or None,
                query=str(args.get("query", "")),
            )
            footer = {
                "archive_id": result["id"],
                "restorable": result["restorable"],
                "source_tokens": result["source_tokens"],
                "compressed_tokens": result["compressed_tokens"],
                "metrics": result["metrics"],
            }
            return result["text"] + "\n\n" + json.dumps(footer, ensure_ascii=False)
        if name == "context_decompress":
            text = self.engine.decompress(str(args.get("archive_id", "")))
            if not text:
                raise ValueError(f"no archive entry {args.get('archive_id')!r}")
            cap = int(args.get("max_chars") or 0)
            return text[:cap] if cap > 0 else text
        if name == "context_archive_search":
            return json.dumps(
                self.engine.archive_search(str(args.get("query", "")), limit=int(args.get("limit", 5))),
                ensure_ascii=False,
                indent=1,
            )
        if name == "context_cache_report":
            from ..session_stats import cache_report

            home = args.get("home") or str(Path.home() / ".dsh")
            return json.dumps(
                cache_report(home, days=float(args.get("days") or 7), limit=int(args.get("limit") or 10)),
                ensure_ascii=False,
                indent=1,
            )
        if name == "context_stats":
            return json.dumps(self.engine.stats(), ensure_ascii=False, indent=1)
        if name == "context_feedback":
            return json.dumps(
                self.engine.record_feedback(
                    str(args.get("pack_id", "")),
                    used=args.get("used_chunk_ids") or args.get("used") or [],
                    rejected=args.get("rejected_chunk_ids") or args.get("rejected") or [],
                    signal=str(args.get("signal") or "used"),
                ),
                ensure_ascii=False,
                indent=1,
            )
        if name == "context_sources":
            return json.dumps(
                {"sources": self.engine.sources_report()}, ensure_ascii=False, indent=1
            )
        raise ValueError(f"unknown tool: {name}")

    def _lines(self):
        """Yield decoded lines, or None for one that exceeds `max_line`.

        `for line in sys.stdin` would buffer an unbounded line in memory before
        any check; read with a limit and drain the oversized remainder instead.
        """
        source = self.stream or sys.stdin
        raw = getattr(source, "buffer", None)
        if raw is None:  # tests may inject a text stream
            for line in source:
                text = line.rstrip("\n")
                if len(text.encode("utf-8")) > self.max_line:
                    yield None
                else:
                    yield text
            return
        while True:
            chunk = raw.readline(self.max_line + 1)
            if not chunk:
                return
            if len(chunk) > self.max_line and not chunk.endswith(b"\n"):
                while True:
                    tail = raw.readline(self.max_line)
                    if not tail or tail.endswith(b"\n"):
                        break
                yield None
                continue
            yield chunk.decode("utf-8", "replace").rstrip("\n")

    def serve(self) -> None:
        for line in self._lines():
            if line is None:
                self._error(None, -32600, "request too large")
                continue
            line = line.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                self._error(None, -32700, "parse error")
                continue
            if isinstance(message, list):
                for item in message:
                    self.handle(item)
            else:
                self.handle(message)


def serve(engine: ContextEngine) -> None:
    engine.ensure_index()
    McpServer(engine).serve()
