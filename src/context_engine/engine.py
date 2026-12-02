"""The engine: index every source, rank, dedupe, assemble a budgeted pack."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Iterable, Sequence

from .config import Config, EngineConfig, SourceSpec
from .dedup import dedupe
from .errors import ProtectionError
from .ir import ContextBundle, ContextChunk, Fidelity, Kind, PackedChunk
from .rank import Ranker
from .retrieval import RetrievalConfig, RetrievalHit, build_factories, build_pipeline
from .sources import build_source
from .sources.skills import tool_name
from .tokenizer import count_tokens, truncate_to_tokens


def _as_kinds(kinds: Sequence[str] | str | None) -> set[str] | None:
    if kinds is None:
        return None
    if isinstance(kinds, str):
        kinds = [kinds]
    return {str(k) for k in kinds}


class ContextEngine:
    def __init__(self, sources: Iterable[SourceSpec] | None = None, config: EngineConfig | None = None):
        self.sources = list(sources or [])
        self.config = config or EngineConfig()
        self.ranker = Ranker(self.config.kind_weights, self.config.mix, self.config.half_life_days)
        self.factories = build_factories(self.config.retrieval.plugins)
        self._pipelines: dict[tuple[tuple[str, ...], int], object] = {}
        # Bumped by every publish so a pipeline built against an older chunk
        # list is never served to a later search.
        self._version = 0
        self._sources: list = []
        self._signature: dict[str, tuple[float, int]] = {}
        self._file_sources: dict[str, object] = {}
        self._offsets: dict[str, int] = {}
        self._last_refresh = 0.0
        self.chunks: list[ContextChunk] = []
        self.indexed_at: float | None = None

    @classmethod
    def from_config(cls, cfg: Config) -> "ContextEngine":
        return cls(cfg.sources, cfg.engine)

    # -- indexing ---------------------------------------------------------
    def index(self) -> list[ContextChunk]:
        chunks: list[ContextChunk] = []
        seen: set[str] = set()
        self._sources = [build_source(spec) for spec in self.sources]
        for source in self._sources:
            for chunk in source.scan():
                if not chunk.content.strip() or chunk.id in seen:
                    continue
                seen.add(chunk.id)
                chunks.append(chunk)
        chunks.sort(key=lambda c: (c.kind.value, c.title))
        self.chunks = chunks
        self._version += 1
        self.indexed_at = time.time()
        self._signature = self._compute_signature()
        self._offsets = {path: sig[1] for path, sig in self._signature.items()}
        self._pipelines.clear()
        return chunks

    # -- live refresh -----------------------------------------------------
    def _compute_signature(self) -> dict[str, tuple[float, int]]:
        signature: dict[str, tuple[float, int]] = {}
        self._file_sources = {}
        for source in self._sources:
            for path in source.candidate_files():
                try:
                    stat = path.stat()
                except OSError:
                    continue
                key = str(path)
                signature[key] = (stat.st_mtime, stat.st_size)
                self._file_sources[key] = source
        return signature

    def refresh(self, force: bool = False) -> dict:
        """Incrementally re-scan changed files.

        Session transcripts grow every turn; re-reading only files whose
        (mtime, size) changed keeps a long conversation cheap to re-index. Chunks
        from a changed path are replaced; everything else is untouched.
        """
        if not self.chunks:
            self.index()
            return {"changed": 0, "chunks": len(self.chunks), "full": True}
        now = time.monotonic()
        if not force and now - self._last_refresh < max(0.0, self.config.refresh_interval_seconds):
            return {"changed": 0, "chunks": len(self.chunks), "throttled": True}
        self._last_refresh = now

        new_signature = self._compute_signature()
        changed = {p for p, sig in new_signature.items() if self._signature.get(p) != sig}
        removed = set(self._signature) - set(new_signature)
        touched = changed | removed
        if not touched:
            self._signature = new_signature
            return {"changed": 0, "chunks": len(self.chunks)}

        fresh: list[ContextChunk] = []
        replaced: set[str] = set(removed)
        appended = 0
        for path in changed:
            old = self._signature.get(path)
            new = new_signature[path]
            source = self._file_sources.get(path)
            if (
                old is not None
                and new[1] > old[1]
                and source is not None
                and getattr(source, "supports_append", False)
            ):
                # Append-only source (line-level sessions): keep old chunks and
                # only parse the new bytes, so ids and windows never shift.
                chunks, consumed = source.scan_append(Path(path), old[1])
                fresh.extend(chunks)
                self._offsets[path] = consumed
                appended += 1
            else:
                replaced.add(path)
        if replaced:
            wanted = [Path(p) for p in replaced]
            for source in self._sources:
                fresh.extend(source.scan(paths=wanted))
        kept = [c for c in self.chunks if not (c.provenance.path in replaced)]
        seen: set[str] = set()
        merged: list[ContextChunk] = []
        for chunk in kept + fresh:
            if not chunk.content.strip() or chunk.id in seen:
                continue
            seen.add(chunk.id)
            merged.append(chunk)
        merged.sort(key=lambda c: (c.kind.value, c.title))
        self.chunks = merged
        self._version += 1
        self._signature = new_signature
        self.indexed_at = time.time()
        self._pipelines.clear()
        for path, sig in new_signature.items():
            if path in replaced:
                self._offsets[path] = sig[1]
        return {
            "changed": len(changed),
            "appended": appended,
            "removed": len(removed),
            "chunks": len(self.chunks),
        }

    def ensure_index(self) -> list[ContextChunk]:
        if not self.chunks:
            self.index()
        return self.chunks

    # -- retrieval plugins ------------------------------------------------
    def register_retriever(self, name: str, factory) -> None:
        """Register a retriever instance/class at runtime (no config reload)."""
        self.factories[name] = factory
        self._pipelines.clear()

    def available_retrievers(self) -> list[str]:
        return sorted(self.factories)

    def _pipeline(self, strategies: Sequence[str] | None = None, chunks=None):
        names = tuple(strategies or self.config.retrieval.strategies or ["bm25"])
        version = self._version
        source = self.chunks if chunks is None else chunks
        key = (names, version)
        cached = self._pipelines.get(key)
        if cached is not None:
            return cached
        cfg = RetrievalConfig(
            strategies=list(names),
            fusion=self.config.retrieval.fusion,
            weights=self.config.retrieval.weights,
            plugins=self.config.retrieval.plugins,
            rrf_k=self.config.retrieval.rrf_k,
        )
        pipeline = build_pipeline(cfg, self.factories)
        pipeline.index(source)
        # A refresh during the build invalidated this view: answer the caller,
        # but do not cache it for a later search that sees the newer chunks.
        if self._version == version:
            self._pipelines[key] = pipeline
        return pipeline

    def stats(self) -> dict:
        counts: dict[str, int] = {}
        tokens: dict[str, int] = {}
        for chunk in self.chunks:
            counts[chunk.kind.value] = counts.get(chunk.kind.value, 0) + 1
            tokens[chunk.kind.value] = tokens.get(chunk.kind.value, 0) + chunk.token_estimate
        return {
            "sources": len(self.sources),
            "source_specs": [s.to_dict() for s in self.sources],
            "chunks": len(self.chunks),
            "invalid_skills": len({
                c.provenance.path
                for c in self.chunks
                if c.metadata.get("validation_errors") and c.provenance.path
            }),
            "by_kind": counts,
            "tokens_by_kind": tokens,
            "total_tokens": sum(tokens.values()),
            "retrieval": {**self.config.retrieval.to_dict(), "available": self.available_retrievers()},
            "indexed_at": self.indexed_at,
            "config": self.config.to_dict(),
        }

    # -- retrieval --------------------------------------------------------
    def search(
        self,
        query: str,
        limit: int = 8,
        kinds: Sequence[str] | str | None = None,
        scope: str | None = None,
        min_score: float = 0.0,
        strategies: Sequence[str] | None = None,
    ) -> list[PackedChunk]:
        self.ensure_index()
        if self.config.auto_refresh:
            self.refresh()
        wanted = _as_kinds(kinds)
        # One snapshot for the pool and the pipeline: a concurrent refresh must
        # not pair an old pool with an index of the new chunk list.
        chunks = self.chunks
        pool = [
            c
            for c in chunks
            if (wanted is None or c.kind.value in wanted) and (scope is None or c.scope == scope)
        ]
        if not pool:
            return []
        hits: list[RetrievalHit] = []
        if query.strip():
            hits = self._pipeline(strategies, chunks).search(query, limit=len(pool))
        relevance = {hit.chunk_id: hit.score for hit in hits}
        ranked = self.ranker.score(query, pool, relevance=relevance)
        explanations = {hit.chunk_id: {"strategy": hit.strategy, **hit.explain} for hit in hits}
        for packed in ranked:
            packed.explain = explanations.get(packed.chunk.id, {})
        return [p for p in ranked if p.score >= min_score][: max(0, limit)]

    def assemble(
        self,
        query: str,
        budget_tokens: int | None = None,
        kinds: Sequence[str] | str | None = None,
        scope: str | None = None,
        min_score: float = 0.0,
        on_protected_overflow: str = "warn",
        available_tools: Sequence[str] | None = None,
        strategies: Sequence[str] | None = None,
    ) -> ContextBundle:
        """Assemble a pack; chunks sharing ``group_id`` are atomic.

        A group containing ``fidelity=exact`` content (skills, rules, facts) is
        never truncated: either all of it fits, or it is dropped whole and the
        bundle carries a violation. ``on_protected_overflow="raise"`` turns that
        violation into a ``ProtectionError`` so a caller cannot accidentally send
        a half skill to a model.

        ``available_tools`` filters skills whose declared tools (``allowed-tools``,
        ``command-tool``, ``mcp__*``) are not present. Unknown tools are not a
        license to hallucinate a procedure: the group is dropped and the bundle
        gets a warning naming the missing tools.
        """
        budget = int(budget_tokens or self.config.budget_tokens)
        ranked = self.search(
            query,
            limit=len(self.chunks) or 1,
            kinds=kinds,
            scope=scope,
            min_score=min_score,
            strategies=strategies,
        )
        unique, dropped = dedupe(ranked, self.config.dup_threshold)
        bundle = ContextBundle(query=query, budget_tokens=budget, dropped=list(dropped))

        units: dict[str, list[PackedChunk]] = {}
        for item in unique:
            key = item.chunk.group_id or item.chunk.id
            units.setdefault(key, []).append(item)
        ordered = sorted(units.items(), key=lambda kv: max(p.score for p in kv[1]), reverse=True)

        tool_set = (
            {tool_name(t).lower() for t in (available_tools or [])} if available_tools is not None else None
        )
        used = 0
        for key, items in ordered:
            required: set[str] = set()
            for item in items:
                required.update(str(t) for t in (item.chunk.metadata.get("required_tools") or []))
            if tool_set is not None and required:
                missing = sorted(t for t in required if t.lower() not in tool_set)
                if missing:
                    for item in items:
                        dropped.append(
                            {"id": item.chunk.id, "title": item.chunk.title, "reason": "missing_tools", "group": key}
                        )
                    bundle.warnings.append(f"skill group {key} needs unavailable tools: {', '.join(missing)}")
                    continue
            protected = any(i.chunk.fidelity is Fidelity.EXACT for i in items)
            cost = sum(i.chunk.token_estimate + 12 for i in items)
            if used + cost <= budget:
                bundle.chunks.extend(items)
                used += cost
                continue
            if protected:
                for i in items:
                    dropped.append(
                        {"id": i.chunk.id, "title": i.chunk.title, "reason": "budget_protected", "group": key}
                    )
                bundle.violations.append(
                    f"protected group {key} needs {cost} tokens, {budget - used} left"
                )
                continue
            for i in items:
                chunk_cost = i.chunk.token_estimate + 12
                if used + chunk_cost <= budget:
                    bundle.chunks.append(i)
                    used += chunk_cost
                else:
                    dropped.append({"id": i.chunk.id, "title": i.chunk.title, "reason": "budget"})

        if not bundle.chunks and ordered and budget > 0:
            top = ordered[0][1][0]
            # Only compressible content may be truncated; a protected chunk must
            # never be cut just to fill an empty pack.
            if top.chunk.fidelity is not Fidelity.EXACT:
                room = max(16, budget - 12)
                text = truncate_to_tokens(top.chunk.content, room)
                top = PackedChunk(
                    chunk=ContextChunk(
                        kind=top.chunk.kind,
                        title=top.chunk.title,
                        content=text,
                        scope=top.chunk.scope,
                        priority=top.chunk.priority,
                        tags=list(top.chunk.tags),
                        fidelity=top.chunk.fidelity,
                        group_id=top.chunk.group_id,
                        provenance=top.chunk.provenance,
                        created_at=top.chunk.created_at,
                        updated_at=top.chunk.updated_at,
                        metadata=dict(top.chunk.metadata),
                    ),
                    score=top.score,
                )
                bundle.chunks.append(top)
                used = top.chunk.token_estimate + 12
                bundle.truncated = True

        bundle.used_tokens = min(budget, used)
        if bundle.violations and on_protected_overflow == "raise":
            raise ProtectionError("; ".join(bundle.violations) + f" (budget={budget})")
        return bundle

    # -- persistence ------------------------------------------------------
    def save(self, path: str | Path) -> Path:
        p = Path(path).expanduser()
        p.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "indexed_at": self.indexed_at,
            "chunks": [c.to_dict() for c in self.chunks],
        }
        p.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        return p

    def load(self, path: str | Path) -> list[ContextChunk]:
        p = Path(path).expanduser()
        payload = json.loads(p.read_text(encoding="utf-8"))
        self.chunks = [ContextChunk.from_dict(item) for item in payload.get("chunks", [])]
        self.indexed_at = payload.get("indexed_at")
        # A loaded index has no trustworthy file signatures. Rebuild the source
        # objects and let the next refresh re-scan every file instead of
        # deleting chunks that it cannot match to a path.
        self._sources = [build_source(spec) for spec in self.sources]
        self._signature = {}
        self._file_sources = {}
        self._offsets = {c.provenance.path: 0 for c in self.chunks if c.provenance.path}
        self._pipelines.clear()
        return self.chunks
