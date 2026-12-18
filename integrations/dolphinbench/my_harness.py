"""DolphinBench harness: context-engine as the memory layer.

Design choices worth stating up front, because they are what the benchmark will
actually score:

* **Ingestion is index-only.** Every history message is written to
  ``memory/<persona>/`` as a dated Markdown file. No model call, no extraction:
  the "memory write" is the file. That is the whole point of this engine — the
  original stays, so nothing can be hallucinated into memory.
* **Retrieval is one budgeted pack.** For a test, ``assemble(question,
  budget=...)`` returns ranked, deduplicated, provenance-carrying context; that
  text is the only memory the model sees.
* **Memory is frozen after ingestion.** ``freeze`` hashes the corpus and
  ``verify_checkpoint`` re-hashes it, so a test cannot quietly write memory.
* **Cost is recorded, not estimated per response.** Token usage comes from each
  API response; the USD figure multiplies those tokens by the prices in
  ``CTXE_USD_PER_MTOK_IN`` / ``_OUT`` (defaults are DeepSeek list prices) and is
  labelled as such in ``identity``.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

from examples.mcp_connection import connect_apps
from harness.adapter import InteractionRecord

def _context_engine_src() -> str:
    """Where the engine lives.

    The harness runs from inside the DolphinBench checkout, so the engine is
    imported either from an installed package or from ``CTXE_SRC`` pointing at
    this repository's ``src`` directory.
    """
    explicit = os.environ.get("CTXE_SRC")
    if explicit:
        return explicit
    try:
        import context_engine  # noqa: F401

        return ""
    except ImportError:
        return ""


CONTEXT_ENGINE_SRC = _context_engine_src()
API_BASE = os.environ.get("CTXE_API_BASE", "https://api.deepseek.com")
MODEL = os.environ.get("CTXE_MODEL", "deepseek-chat")
BUDGET = int(os.environ.get("CTXE_BUDGET", "800"))
PRICE_IN = float(os.environ.get("CTXE_USD_PER_MTOK_IN", "0.28"))
PRICE_OUT = float(os.environ.get("CTXE_USD_PER_MTOK_OUT", "0.42"))

SYSTEM = (
    "You are an assistant with long-term memory of the user's work and personal life.\n"
    "A context pack from that memory is included below; it is the only memory you have.\n"
    "You also have app tools (email, calendar, docs, chat). When the user asks you to do\n"
    "something, call the right tool with the concrete arguments (recipient, date, title,\n"
    "content) taken from the context pack. Never invent an address or a date that is not\n"
    "in the pack; if the pack does not contain it, say so instead of guessing.\n\n"
    "<context-pack>\n{pack}\n</context-pack>"
)
MAX_ROUNDS = 6


def _engine_for(memory_dir: Path):
    if CONTEXT_ENGINE_SRC and CONTEXT_ENGINE_SRC not in sys.path:
        sys.path.insert(0, CONTEXT_ENGINE_SRC)
    from context_engine.config import EngineConfig, SourceSpec
    from context_engine.engine import ContextEngine

    spec = SourceSpec(type="files", path=str(memory_dir), priority=0.6, options={"kind": "doc"})
    engine = ContextEngine([spec], EngineConfig(budget_tokens=BUDGET))
    engine.index()
    return engine


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


class BenchmarkHarness:
    app_python = sys.executable

    def __init__(self, options, work_dir):
        self.options = options or {}
        self.work_dir = Path(work_dir)
        self.memory_root = self.work_dir / "memory"
        self.cost_path = self.work_dir / "cost.jsonl"
        self._engines: dict[str, object] = {}
        self._seq: dict[str, int] = {}

    # -- identity ---------------------------------------------------------
    def identity(self):
        return {
            "harness": "context-engine-dolphinbench",
            "version": 1,
            "model": {"provider": "deepseek", "model": MODEL, "api_base": API_BASE},
            "memory": {
                "engine": "context-engine",
                "write_path": "index-only: history messages become dated markdown files",
                "read_path": "context_assemble(question, budget=%d)" % BUDGET,
                "extraction": "none",
                "restorable": "originals kept verbatim; bot. compress/decompress not used here",
            },
            "pricing_usd_per_mtok": {"input": PRICE_IN, "output": PRICE_OUT, "note": "list-price estimate, not an invoice"},
            "python": sys.version.split()[0],
        }

    # -- memory paths -----------------------------------------------------
    def _persona_dir(self, persona: str) -> Path:
        path = self.memory_root / persona
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _write_memory(self, persona: str, request) -> Path:
        directory = self._persona_dir(persona)
        index = self._seq.get(persona)
        if index is None:
            index = len(list(directory.glob("*.md")))
            self._seq[persona] = index
        self._seq[persona] = index + 1
        stamp = re.sub(r"[^0-9A-Za-z]+", "-", request.narrative_time or "undated")[:24]
        path = directory / f"{index:05d}-{stamp}.md"
        path.write_text(f"[{request.narrative_time}] {request.message}\n", encoding="utf-8")
        return path

    # -- agent ------------------------------------------------------------
    def run_interaction(self, request):
        return asyncio.run(self._run(request))

    async def _run(self, request):
        if request.phase == "ingestion":
            return self._ingest(request)
        # the MCP stdio helper builds a whitelisted child environment, so the
        # app server cannot see PYTHONPATH (where this run installed its deps)
        # unless we put it back explicitly
        request.apps.setdefault("env", {})
        request.apps["env"].setdefault("PYTHONPATH", os.environ.get("PYTHONPATH", ""))
        async with connect_apps(request.apps) as apps:
            tools = (await apps.list_tools()).tools
            return await self.run_agent(request, tools, apps.call_tool)

    def _ingest(self, request) -> InteractionRecord:
        path = self._write_memory(request.persona, request)
        return InteractionRecord(
            {"model": "none (index-only memory write)"},
            [
                {"role": "user", "content": request.dated_message},
                {
                    "role": "assistant",
                    "content": f"indexed into memory: {path.name}",
                    "usage": {"input_tokens": 0, "output_tokens": 0},
                },
            ],
        )

    async def run_agent(self, request, tools, call_app) -> InteractionRecord:
        engine = self._engines.get(request.persona)
        if engine is None:
            engine = _engine_for(self._persona_dir(request.persona))
            self._engines[request.persona] = engine
        pack = engine.assemble(request.message, budget_tokens=BUDGET).render()
        messages = [
            {"role": "system", "content": SYSTEM.format(pack=pack)},
            {"role": "user", "content": request.dated_message},
        ]
        tool_schema = [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": (tool.description or "")[:1024],
                    "parameters": tool.inputSchema or {"type": "object", "properties": {}},
                },
            }
            for tool in tools
        ]
        settings = {"model": MODEL, "temperature": 0, "memory": "context-engine", "budget_tokens": BUDGET}
        for _ in range(MAX_ROUNDS):
            reply = self._chat(messages, tool_schema)
            usage = reply.get("usage") or {}
            assistant = {"role": "assistant", "content": reply.get("content") or ""}
            calls = reply.get("tool_calls") or []
            if calls:
                assistant["tool_calls"] = calls
            assistant["usage"] = {
                "input_tokens": int(usage.get("prompt_tokens") or 0),
                "output_tokens": int(usage.get("completion_tokens") or 0),
            }
            messages.append(assistant)
            self._record_cost(request.persona, assistant["usage"])
            if not calls:
                break
            for call in calls:
                name = call["function"]["name"]
                try:
                    arguments = json.loads(call["function"].get("arguments") or "{}")
                except json.JSONDecodeError:
                    arguments = {}
                result = await call_app(name, arguments)
                text = getattr(result, "content", None) or ""
                if isinstance(text, list):
                    text = " ".join(str(getattr(part, "text", part)) for part in text)
                messages.append(
                    {"role": "tool", "tool_call_id": call.get("id"), "content": str(text)[:4000]}
                )
        return InteractionRecord(settings, messages)

    def _chat(self, messages, tools):
        key = os.environ.get("DEEPSEEK_API_KEY", "")
        if not key:
            raise RuntimeError("DEEPSEEK_API_KEY is required for the tests phase")
        payload = {
            "model": MODEL,
            "messages": messages,
            "temperature": 0,
            "stream": False,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        request = urllib.request.Request(
            f"{API_BASE.rstrip('/')}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={"content-type": "application/json", "authorization": f"Bearer {key}"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                body = json.loads(response.read().decode("utf-8", "replace"))
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise RuntimeError(f"model call failed: {exc}") from exc
        choice = (body.get("choices") or [{}])[0].get("message") or {}
        return {
            "content": choice.get("content") or "",
            "tool_calls": choice.get("tool_calls") or [],
            "usage": body.get("usage") or {},
        }

    # -- memory freeze ----------------------------------------------------
    def freeze(self, persona):
        directory = self._persona_dir(persona)
        files = sorted(directory.glob("*.md"))
        checkpoint = {
            "persona": persona,
            "files": len(files),
            "bytes": sum(p.stat().st_size for p in files),
            "digest": hashlib.sha256("".join(_sha(p) for p in files).encode()).hexdigest(),
            "memory": "context-engine index over the dated files",
        }
        (directory / ".checkpoint.json").write_text(json.dumps(checkpoint), encoding="utf-8")
        return checkpoint

    def verify_checkpoint(self, persona, checkpoint):
        directory = self._persona_dir(persona)
        files = sorted(p for p in directory.glob("*.md"))
        digest = hashlib.sha256("".join(_sha(p) for p in files).encode()).hexdigest()
        if digest != checkpoint.get("digest") or len(files) != checkpoint.get("files"):
            raise ValueError(f"memory for {persona} changed after freeze")

    # -- cost -------------------------------------------------------------
    def _record_cost(self, persona, usage):
        self.cost_path.parent.mkdir(parents=True, exist_ok=True)
        with self.cost_path.open("a", encoding="utf-8") as handle:
            handle.write(
                json.dumps(
                    {
                        "persona": persona,
                        "input_tokens": usage["input_tokens"],
                        "output_tokens": usage["output_tokens"],
                    }
                )
                + "\n"
            )

    def total_cost_usd(self, phase):
        # Ingestion makes no model calls, so its cost is 0 by construction.
        if phase == "ingestion":
            return 0.0
        if not self.cost_path.exists():
            return 0.0
        prompt = completion = 0
        for line in self.cost_path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            prompt += int(row.get("input_tokens") or 0)
            completion += int(row.get("output_tokens") or 0)
        return round(prompt / 1e6 * PRICE_IN + completion / 1e6 * PRICE_OUT, 6)
