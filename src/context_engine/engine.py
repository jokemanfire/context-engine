"""The engine: index every source, rank, dedupe, assemble a budgeted pack."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Iterable, Sequence

from .archive import Archive, compress_and_store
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
        self._pipelines: dict[tuple[str, ...], object] = {}
        self._sources: list = []
        self._signature: dict[str, tuple[float, int]] = {}
        self._file_sources: dict[str, object] = {}
        self._offsets: dict[str, int] = {}
        self._last_refresh = 0.0
        self.chunks: list[ContextChunk] = []
        self.indexed_at: float | None = None
        self._archive: Archive | None = None
        self._compressor = None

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

    def _pipeline(self, strategies: Sequence[str] | None = None):
        names = tuple(strategies or self.config.retrieval.strategies or ["bm25"])
        cached = self._pipelines.get(names)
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
        pipeline.index(self.chunks)
        self._pipelines[names] = pipeline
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
        pool = [
            c
            for c in self.chunks
            if (wanted is None or c.kind.value in wanted) and (scope is None or c.scope == scope)
        ]
        if not pool:
            return []
        hits: list[RetrievalHit] = []
        if query.strip():
            hits = self._pipeline(strategies).search(query, limit=len(pool))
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
        # Dedup is O(n^2); the greedy packer below can only place budget//12
        # chunks, so ranking the whole corpus first is wasted work (local patch).
        candidate_limit = min(len(self.chunks) or 1, int(self.config.dedupe_candidates))
        ranked = self.search(
            query,
            limit=candidate_limit,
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

    # -- reversible compression -------------------------------------------
    @property
    def archive(self) -> Archive | None:
        """Content-addressed store of pre-compression originals (None if unset)."""
        if not self.config.archive_dir:
            return None
        if self._archive is None:
            self._archive = Archive(self.config.archive_dir)
        return self._archive

    @property
    def compressor(self):
        """The configured compressor (heuristic | llm | command | checkpoint)."""
        if self._compressor is None:
            from .compressors import build_compressor

            self._compressor = build_compressor(self.config.compress)
        return self._compressor

    def compress(
        self,
        text: str,
        max_tokens: int = 400,
        model: str | None = None,
        query: str = "",
        allow_overflow: bool = False,
    ) -> dict:
        """Compress ``text``; when an archive is configured the original is kept.

        Without ``archive_dir`` this behaves like upstream: a one-way summary
        whose ``restorable`` flag is False.
        """
        from .compressors import build_compressor
        from .distill.evaluate import evaluate_compression

        compressor = build_compressor(self.config.compress, model) if model else self.compressor
        compressed = compressor.compress(text, max_tokens)
        used_fallback = getattr(compressor, "last", "") == "fallback"
        archive = self.archive
        if archive is None:
            return {
                "id": "",
                "created": False,
                "text": compressed,
                "metrics": evaluate_compression(text, compressed),
                "source_tokens": None,
                "compressed_tokens": None,
                "ratio": None,
                "restorable": False,
                "compressor": getattr(compressor, "name", "heuristic"),
                "fallback_used": used_fallback,
            }
        result = compress_and_store(
            archive, text, max_tokens=max_tokens, model=getattr(compressor, "name", "heuristic"),
            query=query, allow_overflow=allow_overflow, tags=["compress"],
            compressed=compressed,
        )
        result["compressor"] = getattr(compressor, "name", "heuristic")
        result["fallback_used"] = used_fallback
        return result

    def decompress(self, entry_id: str) -> str:
        """Restore a compressed original byte-for-byte; '' when unknown."""
        archive = self.archive
        return archive.text(entry_id) if archive is not None else ""

    def archive_search(self, query: str, limit: int = 5) -> list[dict]:
        archive = self.archive
        if archive is None:
            return []
        return [
            {**entry.to_dict(), "score": round(score / (score + 1.0), 4), "text": archive.text(entry.id)}
            for entry, score in archive.search(query, limit=limit)
        ]

    # -- persistence ------------------------------------------------------
    def save(self, path: str | Path) -> Path:
        p = Path(path).expanduser()
        p.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 2,
            "indexed_at": self.indexed_at,
            "chunks": [c.to_dict() for c in self.chunks],
            # Persisting the file signatures is what makes a saved index worth
            # loading: without them the next refresh rescans every file, which
            # is exactly the cost the cache exists to avoid (local patch).
            "signature": {k: list(v) for k, v in self._signature.items()},
        }
        # Atomic replace: several processes (CLI, MCP server) may save the same
        # cache, and a half-written cache would poison the next load.
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, p)
        return p

    def load(self, path: str | Path) -> list[ContextChunk]:
        p = Path(path).expanduser()
        payload = json.loads(p.read_text(encoding="utf-8"))
        self.chunks = [ContextChunk.from_dict(item) for item in payload.get("chunks", [])]
        self.indexed_at = payload.get("indexed_at")
        # Rebuild the source objects; then either restore the saved signatures
        # (so refresh only touches changed files) or, for a version-1 cache,
        # fall back to a full rescan on the next refresh.
        self._sources = [build_source(spec) for spec in self.sources]
        self._file_sources = {}
        self._offsets = {}
        self._pipelines.clear()
        saved = payload.get("signature")
        if isinstance(saved, dict) and payload.get("version", 1) >= 2:
            # One pass builds path -> owning source, exactly like
            # _compute_signature does, then restored signatures are filtered to
            # files the current config still covers.
            for source in self._sources:
                for cf in source.candidate_files():
                    self._file_sources[str(cf)] = source
            self._signature = {
                str(k): (float(v[0]), int(v[1]))
                for k, v in saved.items()
                if isinstance(v, (list, tuple)) and str(k) in self._file_sources
            }
            self._offsets = {path_key: sig[1] for path_key, sig in self._signature.items()}
        else:
            self._signature = {}
        return self.chunks

