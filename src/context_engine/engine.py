"""The engine: index every source, rank, dedupe, assemble a budgeted pack."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Iterable, Sequence

from .config import Config, EngineConfig, SourceSpec
from .dedup import dedupe
from .ir import ContextBundle, ContextChunk, Kind, PackedChunk
from .rank import Ranker
from .sources import build_source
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
        self.chunks: list[ContextChunk] = []
        self.indexed_at: float | None = None

    @classmethod
    def from_config(cls, cfg: Config) -> "ContextEngine":
        return cls(cfg.sources, cfg.engine)

    # -- indexing ---------------------------------------------------------
    def index(self) -> list[ContextChunk]:
        chunks: list[ContextChunk] = []
        seen: set[str] = set()
        for spec in self.sources:
            source = build_source(spec)
            for chunk in source.scan():
                if not chunk.content.strip() or chunk.id in seen:
                    continue
                seen.add(chunk.id)
                chunks.append(chunk)
        chunks.sort(key=lambda c: (c.kind.value, c.title))
        self.chunks = chunks
        self.indexed_at = time.time()
        return chunks

    def ensure_index(self) -> list[ContextChunk]:
        if not self.chunks:
            self.index()
        return self.chunks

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
            "by_kind": counts,
            "tokens_by_kind": tokens,
            "total_tokens": sum(tokens.values()),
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
    ) -> list[PackedChunk]:
        self.ensure_index()
        wanted = _as_kinds(kinds)
        pool = [
            c
            for c in self.chunks
            if (wanted is None or c.kind.value in wanted) and (scope is None or c.scope == scope)
        ]
        if not pool:
            return []
        ranked = self.ranker.score(query, pool)
        return [p for p in ranked if p.score >= min_score][: max(0, limit)]

    def assemble(
        self,
        query: str,
        budget_tokens: int | None = None,
        kinds: Sequence[str] | str | None = None,
        scope: str | None = None,
        min_score: float = 0.0,
    ) -> ContextBundle:
        budget = int(budget_tokens or self.config.budget_tokens)
        ranked = self.search(query, limit=len(self.chunks) or 1, kinds=kinds, scope=scope, min_score=min_score)
        unique, dropped = dedupe(ranked, self.config.dup_threshold)
        bundle = ContextBundle(query=query, budget_tokens=budget, dropped=list(dropped))
        used = 0
        for item in unique:
            cost = item.chunk.token_estimate + 12  # provenance header overhead
            if used + cost > budget:
                dropped.append({"id": item.chunk.id, "title": item.chunk.title, "reason": "budget"})
                continue
            bundle.chunks.append(item)
            used += cost
        if not bundle.chunks and unique and budget > 0:
            top = unique[0]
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
        return self.chunks
