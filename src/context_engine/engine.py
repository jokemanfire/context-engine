"""The engine: index every source, rank, dedupe, assemble a budgeted pack."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
import uuid
from collections import OrderedDict
from pathlib import Path
from typing import Iterable, Sequence

from .archive import Archive, compress_and_store
from .config import Config, EngineConfig, SourceSpec
from .dedup import dedupe
from .errors import ProtectionError
from .evolution import (
    EvolutionConfig,
    EvolutionDisabled,
    EvolutionError,
    EvolutionStore,
)
from .ir import ContextBundle, ContextChunk, Fidelity, Kind, PackedChunk, SourceClass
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


def _as_classes(classes: Sequence[str] | str | None) -> set[str] | None:
    if classes is None:
        return None
    if isinstance(classes, str):
        classes = [classes]
    wanted = {str(c).strip().lower() for c in classes}
    unknown = wanted - {c.value for c in SourceClass}
    if unknown:
        raise ValueError(
            f"unknown source class: {', '.join(sorted(unknown))} "
            f"(expected static or dynamic)"
        )
    return wanted


class ContextEngine:
    def __init__(
        self,
        sources: Iterable[SourceSpec] | None = None,
        config: EngineConfig | None = None,
        evolution: EvolutionConfig | None = None,
    ):
        self.sources = list(sources or [])
        self.config = config or EngineConfig()
        self.evolution_config = evolution or EvolutionConfig()
        # Evolution is opt-in: the store only exists when the operator enables
        # it, and its promoted weights seed the ranker at startup.
        self.evolution: EvolutionStore | None = None
        weights = dict(self.config.kind_weights)
        if self.evolution_config.enabled:
            evo_cfg = EvolutionConfig.from_dict(
                {**self.evolution_config.to_dict(), "path": self._evolution_path()}
            )
            self.evolution = EvolutionStore(evo_cfg, self.config.kind_weights)
            weights.update(self.evolution.state.kind_weights)
        self._packs: "OrderedDict[str, dict]" = OrderedDict()
        self._pack_limit = 256
        self.ranker = Ranker(weights, self.config.mix, self.config.half_life_days)
        self.factories = build_factories(self.config.retrieval.plugins)
        self._pipelines: dict[tuple[tuple[str, ...], int], object] = {}
        # Bumped by every publish so a pipeline built against an older chunk
        # list is never served to a later search.
        self._version = 0
        self._sources: list = []
        # `(class, key)` per configured source, in spec order. The key is what
        # chunks carry as `metadata["source_key"]` so a report can attribute
        # every chunk to the spec that produced it, even when several specs
        # share a type.
        self._identities: list[tuple[SourceClass, str]] = []
        self._file_identity: dict[str, tuple[SourceClass, str]] = {}
        self._signature: dict[str, tuple[float, int]] = {}
        # Optional SQLite cache of the last published chunk list. A cache miss
        # or any cache error falls back to a full scan: it is an optimization,
        # never a correctness dependency.
        self.cache_path: str | None = getattr(self.config, "cache_path", None)
        self._cache_lock = threading.Lock()
        self._index_lock = threading.Lock()
        self._file_sources: dict[str, object] = {}
        self._offsets: dict[str, int] = {}
        self._last_refresh = 0.0
        self.chunks: list[ContextChunk] = []
        self.indexed_at: float | None = None
        self._archive: Archive | None = None
        self._compressor = None

    @classmethod
    def from_config(cls, cfg: Config) -> "ContextEngine":
        return cls(cfg.sources, cfg.engine, cfg.evolution)

    def _evolution_path(self) -> str:
        if self.evolution_config.path:
            return self.evolution_config.path
        if self.config.cache_path:
            return str(Path(self.config.cache_path).expanduser().parent / "evolution.json")
        return str(Path.home() / ".context-engine" / "evolution.json")

    # -- self-evolution (opt-in) -----------------------------------------
    def _remember_pack(self, bundle: ContextBundle) -> None:
        kinds = {item.chunk.id: item.chunk.kind.value for item in bundle.chunks}
        self._packs[bundle.pack_id] = {
            "id": bundle.pack_id,
            "query": bundle.query,
            "chunks": kinds,
            "ts": time.time(),
        }
        while len(self._packs) > self._pack_limit:
            self._packs.popitem(last=False)

    def record_feedback(
        self,
        pack_id: str,
        used: Sequence[str] | None = None,
        rejected: Sequence[str] | None = None,
        signal: str = "used",
    ) -> dict:
        if self.evolution is None:
            raise EvolutionDisabled("evolution is disabled ([evolution] enabled = false)")
        pack = self._packs.get(pack_id)
        if pack is None:
            raise EvolutionError(f"unknown pack id: {pack_id}")
        return self.evolution.record(pack, used or [], rejected or [], signal)

    def evolution_snapshot(self) -> dict:
        if self.evolution is None:
            return {"enabled": False, "version": 0, "samples": 0, "kind_weights": {}}
        return self.evolution.snapshot()

    def evolution_preview(self) -> dict:
        if self.evolution is None:
            raise EvolutionDisabled("evolution is disabled ([evolution] enabled = false)")
        return self.evolution.preview()

    def evolution_promote(self) -> dict:
        if self.evolution is None:
            raise EvolutionDisabled("evolution is disabled ([evolution] enabled = false)")
        result = self.evolution.promote()
        weights = {**self.config.kind_weights, **result["kind_weights"]}
        self.ranker = Ranker(weights, self.config.mix, self.config.half_life_days)
        return result

    # -- indexing ---------------------------------------------------------
    def _build_sources(self) -> None:
        """Instantiate adapters and resolve each spec's static/dynamic class."""
        self._sources = [build_source(spec) for spec in self.sources]
        self._identities = []
        for index, (spec, source) in enumerate(zip(self.sources, self._sources)):
            self._identities.append(
                (self._resolve_class(spec, source), f"{spec.type}:{index}")
            )

    def _resolve_class(self, spec: SourceSpec, source: object) -> SourceClass:
        """Explicit `class` wins; otherwise the adapter declares its own."""
        configured = str(getattr(spec, "source_class", "auto") or "auto").lower()
        if configured in {c.value for c in SourceClass}:
            return SourceClass(configured)
        return getattr(source, "source_class", SourceClass.STATIC)

    @staticmethod
    def _tag(chunk: ContextChunk, identity: tuple[SourceClass, str]) -> None:
        klass, key = identity
        chunk.metadata.setdefault("source_class", klass.value)
        chunk.metadata.setdefault("source_key", key)

    def _tag_fresh(self, chunks: Iterable[ContextChunk]) -> None:
        """Attribute refresh output to a spec (path first, type as fallback)."""
        by_type = {key.split(":", 1)[0]: (klass, key) for klass, key in self._identities}
        for chunk in chunks:
            identity = self._file_identity.get(chunk.provenance.path or "")
            if identity is None:
                identity = by_type.get(chunk.provenance.source)
            if identity is not None:
                self._tag(chunk, identity)

    def index(self) -> list[ContextChunk]:
        self._build_sources()
        signature = self._compute_signature()
        if self.cache_path:
            cached = self._load_cache(signature)
            if cached is not None:
                self._publish(cached, signature)
                return cached
        chunks: list[ContextChunk] = []
        seen: set[str] = set()
        for source, identity in zip(self._sources, self._identities):
            for chunk in source.scan():
                if not chunk.content.strip() or chunk.id in seen:
                    continue
                self._tag(chunk, identity)
                seen.add(chunk.id)
                chunks.append(chunk)
        chunks.sort(key=lambda c: (c.kind.value, c.title))
        self._publish(chunks, signature)
        self._save_cache(signature)
        return chunks

    def _publish(self, chunks: list[ContextChunk], signature: dict[str, tuple[float, int]]) -> None:
        self.chunks = chunks
        self.indexed_at = time.time()
        self._signature = signature
        self._offsets = {path: sig[1] for path, sig in signature.items()}
        self._version += 1
        self._pipelines.clear()

    # -- on-disk cache ----------------------------------------------------
    CACHE_SCHEMA = "2"

    def _signature_digest(self, signature: dict[str, tuple[float, int]]) -> str:
        payload = {
            "schema": self.CACHE_SCHEMA,
            "sources": [spec.to_dict() for spec in self.sources],
            "files": sorted(
                (path, float(mtime), int(size)) for path, (mtime, size) in signature.items()
            ),
        }
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()

    def _cache_file(self) -> Path | None:
        if not self.cache_path:
            return None
        return Path(self.cache_path).expanduser()

    def _load_cache(self, signature: dict[str, tuple[float, int]]) -> list[ContextChunk] | None:
        path = self._cache_file()
        if path is None or not path.is_file():
            return None
        try:
            with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as db:
                meta = dict(db.execute("select key, value from meta").fetchall())
                if meta.get("schema") != self.CACHE_SCHEMA:
                    return None
                if meta.get("signature") != self._signature_digest(signature):
                    return None
                rows = db.execute("select json from chunks order by ord").fetchall()
            chunks = [ContextChunk.from_dict(json.loads(row[0])) for row in rows]
            return chunks or None
        except (sqlite3.Error, OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
            return None

    def _save_cache(self, signature: dict[str, tuple[float, int]]) -> None:
        path = self._cache_file()
        if path is None:
            return
        try:
            self._write_cache(path, signature)
        except (sqlite3.Error, OSError):
            # A truncated or foreign file at the cache path must not disable
            # caching forever: drop it once and rewrite.
            try:
                path.unlink(missing_ok=True)
                self._write_cache(path, signature)
            except (sqlite3.Error, OSError):
                return

    def _write_cache(self, path: Path, signature: dict[str, tuple[float, int]]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._cache_lock, sqlite3.connect(path) as db:
            db.execute("create table if not exists meta(key text primary key, value text not null)")
            db.execute(
                "create table if not exists chunks(ord integer primary key, json text not null)"
            )
            db.execute("delete from chunks")
            db.executemany(
                "insert into chunks(ord, json) values (?, ?)",
                [
                    (index, json.dumps(chunk.to_dict(), ensure_ascii=False))
                    for index, chunk in enumerate(self.chunks)
                ],
            )
            db.execute(
                "insert or replace into meta(key, value) values ('schema', ?), ('signature', ?)",
                (self.CACHE_SCHEMA, self._signature_digest(signature)),
            )

    # -- live refresh -----------------------------------------------------
    def _compute_signature(self) -> dict[str, tuple[float, int]]:
        signature: dict[str, tuple[float, int]] = {}
        self._file_sources = {}
        for source, identity in zip(self._sources, self._identities):
            for path in source.candidate_files():
                try:
                    stat = path.stat()
                except OSError:
                    continue
                key = str(path)
                signature[key] = (stat.st_mtime, stat.st_size)
                self._file_sources[key] = source
                # Keep identities for paths that disappear: a scoped refresh
                # still has to tell whether a deleted file was static or
                # dynamic in order to decide if it is in scope.
                self._file_identity[key] = identity
        return signature

    def refresh(self, force: bool = False, classes: Sequence[str] | str | None = None) -> dict:
        """Incrementally re-scan changed files.

        Session transcripts grow every turn; re-reading only files whose
        (mtime, size) changed keeps a long conversation cheap to re-index. Chunks
        from a changed path are replaced; everything else is untouched.

        ``classes`` narrows the scan to ``static`` or ``dynamic`` sources. A
        scoped refresh leaves files outside the scope (and their recorded
        signatures) alone, so their pending changes are picked up by a later
        full refresh instead of being silently marked current; for the same
        reason it does not rewrite the on-disk cache, whose signature must
        describe the whole index.
        """
        wanted_classes = _as_classes(classes)
        scoped = wanted_classes is not None

        if not self.chunks:
            self.index()
            return {"changed": 0, "chunks": len(self.chunks), "full": True}
        now = time.monotonic()
        if not force and now - self._last_refresh < max(0.0, self.config.refresh_interval_seconds):
            return {"changed": 0, "chunks": len(self.chunks), "throttled": True}
        self._last_refresh = now

        new_signature = self._compute_signature()

        def in_scope(path: str) -> bool:
            if not scoped:
                return True
            identity = self._file_identity.get(path)
            return identity is not None and identity[0].value in wanted_classes

        changed = {
            p for p, sig in new_signature.items() if in_scope(p) and self._signature.get(p) != sig
        }
        removed = {p for p in self._signature if in_scope(p) and p not in new_signature}
        touched = changed | removed
        if not touched:
            if not scoped:
                self._signature = new_signature
            else:
                self._signature.update({p: new_signature[p] for p in new_signature if in_scope(p)})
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
        self._tag_fresh(fresh)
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
        if scoped:
            # Only the paths this call actually considered become current.
            self._signature.update({p: new_signature[p] for p in changed})
            for path in removed:
                self._signature.pop(path, None)
        else:
            self._signature = new_signature
        self.indexed_at = time.time()
        self._pipelines.clear()
        for path, sig in new_signature.items():
            if path in replaced:
                self._offsets[path] = sig[1]
        if not scoped:
            self._save_cache(new_signature)
        report = {
            "changed": len(changed),
            "appended": appended,
            "removed": len(removed),
            "chunks": len(self.chunks),
        }
        if scoped:
            report["scoped"] = sorted(wanted_classes or ())
        return report

    def ensure_index(self) -> list[ContextChunk]:
        if self.chunks:
            return self.chunks
        # Two first requests may race here; only one may scan the sources.
        with self._index_lock:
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

    def _class_totals(self, packed: Iterable[PackedChunk]) -> dict[str, dict[str, int]]:
        totals = {c.value: {"chunks": 0, "tokens": 0} for c in SourceClass}
        for item in packed:
            bucket = totals[self._chunk_class(item.chunk)]
            bucket["chunks"] += 1
            bucket["tokens"] += item.chunk.token_estimate
        return {name: value for name, value in totals.items() if value["chunks"]}

    def _chunk_class(self, chunk: ContextChunk) -> str:
        """Static/dynamic for one chunk, tolerant of a hand-built chunk list."""
        declared = chunk.metadata.get("source_class")
        if declared in {c.value for c in SourceClass}:
            return str(declared)
        for klass, key in self._identities:
            if key.split(":", 1)[0] == chunk.provenance.source:
                return klass.value
        return SourceClass.STATIC.value

    def sources_report(self) -> list[dict]:
        """One row per configured source, with its class and indexed size."""
        rows: list[dict] = []
        for spec, (klass, key) in zip(self.sources, self._identities):
            owned = [c for c in self.chunks if c.metadata.get("source_key") == key]
            row = spec.to_dict()
            row["class"] = klass.value
            row["chunks"] = len(owned)
            row["tokens"] = sum(c.token_estimate for c in owned)
            rows.append(row)
        return rows

    def stats(self) -> dict:
        counts: dict[str, int] = {}
        tokens: dict[str, int] = {}
        by_class: dict[str, dict[str, int]] = {
            c.value: {"sources": 0, "chunks": 0, "tokens": 0} for c in SourceClass
        }
        for chunk in self.chunks:
            counts[chunk.kind.value] = counts.get(chunk.kind.value, 0) + 1
            tokens[chunk.kind.value] = tokens.get(chunk.kind.value, 0) + chunk.token_estimate
            bucket = by_class[self._chunk_class(chunk)]
            bucket["chunks"] += 1
            bucket["tokens"] += chunk.token_estimate
        for klass, _ in self._identities:
            by_class[klass.value]["sources"] += 1
        return {
            "sources": len(self.sources),
            "source_specs": [
                {**spec.to_dict(), "class": klass.value}
                for spec, (klass, _) in zip(self.sources, self._identities)
            ],
            "by_class": by_class,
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
            "evolution": self.evolution_snapshot(),
            "config": self.config.to_dict(),
        }

    def _auto_refresh_classes(self) -> str | None:
        """Auto-refresh rescans dynamic inputs only, unless asked otherwise.

        Static inputs are operator-edited; rescanning them on every search buys
        nothing. A stack with no dynamic source at all keeps the old
        whole-index refresh, since nothing else would ever pick up an edit.
        """
        if self.config.auto_refresh_static:
            return None
        if any(klass is SourceClass.DYNAMIC for klass, _ in self._identities):
            return SourceClass.DYNAMIC.value
        return None

    # -- retrieval --------------------------------------------------------
    def search(
        self,
        query: str,
        limit: int = 8,
        kinds: Sequence[str] | str | None = None,
        scope: str | None = None,
        min_score: float = 0.0,
        strategies: Sequence[str] | None = None,
        classes: Sequence[str] | str | None = None,
    ) -> list[PackedChunk]:
        self.ensure_index()
        if self.config.auto_refresh:
            self.refresh(classes=self._auto_refresh_classes())
        wanted = _as_kinds(kinds)
        wanted_classes = _as_classes(classes)
        # One snapshot for the pool and the pipeline: a concurrent refresh must
        # not pair an old pool with an index of the new chunk list.
        chunks = self.chunks
        pool = [
            c
            for c in chunks
            if (wanted is None or c.kind.value in wanted)
            and (scope is None or c.scope == scope)
            and (wanted_classes is None or self._chunk_class(c) in wanted_classes)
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
        classes: Sequence[str] | str | None = None,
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
            classes=classes,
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
        bundle.by_class = self._class_totals(bundle.chunks)
        if self.evolution is not None:
            bundle.pack_id = uuid.uuid4().hex
            self._remember_pack(bundle)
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

