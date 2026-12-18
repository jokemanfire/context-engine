"""Pluggable retrieval strategies.

BM25 and dense vectors both have blind spots: BM25 misses paraphrase, vectors
blur exact identifiers and cannot express "these two chunks talk about the same
entity". So retrieval is a plugin surface, not a hard-coded step:

- a retriever only turns a query into ``chunk_id -> score in [0, 1]``;
- policy (kind prior, recency, priority) stays in ``Ranker``;
- multiple retrievers are fused (weighted score fusion or RRF);
- third-party retrievers load from ``module:Class`` in config.

Built-ins: ``bm25``, ``entity`` (entity graph, no embeddings), ``hash-vector``
(offline char-ngram cosine, a placeholder for a real embedding model).
"""

from __future__ import annotations

import hashlib
import importlib
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Protocol, runtime_checkable

from .ir import ContextChunk
from .rank import bm25, tokenize

EntityMap = dict[str, dict[str, float]]


@dataclass
class RetrievalConfig:
    strategies: list[str] = field(default_factory=lambda: ["bm25"])
    fusion: str = "weighted"  # weighted | rrf
    weights: dict[str, float] = field(default_factory=dict)
    plugins: list[str] = field(default_factory=list)
    rrf_k: int = 60

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RetrievalConfig":
        cfg = cls()
        if isinstance(data.get("strategies"), list):
            cfg.strategies = [str(s) for s in data["strategies"]]
        if data.get("fusion"):
            cfg.fusion = str(data["fusion"])
        if isinstance(data.get("weights"), dict):
            cfg.weights = {str(k): float(v) for k, v in data["weights"].items()}
        if isinstance(data.get("plugins"), list):
            cfg.plugins = [str(p) for p in data["plugins"]]
        if data.get("rrf_k"):
            cfg.rrf_k = int(data["rrf_k"])
        return cfg

    def to_dict(self) -> dict[str, Any]:
        return {
            "strategies": self.strategies,
            "fusion": self.fusion,
            "weights": self.weights,
            "plugins": self.plugins,
            "rrf_k": self.rrf_k,
        }


@dataclass
class RetrievalHit:
    chunk_id: str
    score: float
    strategy: str = ""
    explain: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class Retriever(Protocol):
    name: str

    def index(self, chunks: list[ContextChunk]) -> None: ...

    def search(self, query: str, limit: int = 50) -> list[RetrievalHit]: ...


def _saturate(score: float) -> float:
    """Map an unbounded positive score into [0, 1) without batch normalisation."""
    return score / (score + 1.0) if score > 0 else 0.0


class BM25Retriever:
    name = "bm25"

    def __init__(self) -> None:
        self.ids: list[str] = []
        self.docs: list[list[str]] = []

    def index(self, chunks: list[ContextChunk]) -> None:
        self.ids = [c.id for c in chunks]
        self.docs = [tokenize(c.title + "\n" + c.content) for c in chunks]

    def search(self, query: str, limit: int = 50) -> list[RetrievalHit]:
        q = tokenize(query)
        if not q or not self.docs:
            return []
        raw = bm25(q, self.docs)
        hits = [
            RetrievalHit(self.ids[i], _saturate(score), self.name, {"bm25": round(score, 4)})
            for i, score in enumerate(raw)
            if score > 0
        ]
        hits.sort(key=lambda h: h.explain["bm25"], reverse=True)
        return hits[:limit]


_QUOTED = re.compile(r"[`「“\"]([^`」”\"\n]{2,60})[`」”\"]")
_PATH = re.compile(r"(?<![\w/])((?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+\.(?:md|py|rs|json|toml|ya?ml|txt|sh))")
_SNAKE = re.compile(r"\b([A-Za-z][A-Za-z0-9]*(?:_[A-Za-z0-9]+)+)\b")
_CAMEL = re.compile(r"\b([A-Z][a-z0-9]+(?:[A-Z][a-z0-9]+)+)\b")
_VERSION = re.compile(r"\b(v?\d+\.\d+(?:\.\d+)?)\b")
_MCP = re.compile(r"\b(mcp__[A-Za-z0-9_]+(?:__[A-Za-z0-9_]+)*)\b")
_CJK_RUN = re.compile(r"([\u4e00-\u9fff]{2,12})")
_CJK_STOP = {
    "的是", "一个", "我们", "这个", "那个", "可以", "如果", "因为", "所以",
    "没有", "不是", "就是", "需要", "使用", "进行", "以及", "或者", "但是",
    "然后", "已经", "还在", "这里", "那里", "什么", "怎么", "如何", "为什么",
}


def _cjk_terms(run: str) -> set[str]:
    """Runs plus 2 and 4 char n-grams: no segmenter, but phrase-level matching works.

    3-grams are skipped on purpose (local patch): they roughly tripled the entity
    set for a marginal recall gain, and entity indexing is the slow part of a
    cold start on a 4.5k-chunk corpus.
    """
    terms = {run}
    for size in (2, 4):
        for i in range(len(run) - size + 1):
            terms.add(run[i : i + size])
    return terms


def extract_entities(text: str, budget_chars: int = 1200) -> set[str]:
    """Identifiers, paths, quoted terms, versions, CJK terms.

    ``budget_chars`` bounds how much of a chunk is scanned (local patch): entity
    association is a routing signal, and the head of a 2400-char window carries
    the topic while the tail mostly repeats it.
    """
    if len(text) > budget_chars:
        text = text[:budget_chars]
    found: set[str] = set()
    for pattern in (_QUOTED, _PATH, _SNAKE, _CAMEL, _VERSION, _MCP):
        found.update(m.group(1).strip().lower() for m in pattern.finditer(text))
    for match in _CJK_RUN.finditer(text):
        found.update(_cjk_terms(match.group(1)))
    return {e for e in found if len(e) >= 2 and e not in _CJK_STOP}


class EntityRetriever:
    """Entity graph retrieval: no embeddings, but explicit entity association.

    Chunks are linked when they share rare entities. A query is expanded one hop
    along that graph, so a chunk that does not contain the exact query term can
    still surface when it shares a specific entity with a matching chunk.
    """

    name = "entity"

    def __init__(self) -> None:
        self.text: dict[str, str] = {}
        self.entities: EntityMap = defaultdict(dict)
        self.graph: dict[str, Counter[str]] = defaultdict(Counter)

    def index(self, chunks: list[ContextChunk]) -> None:
        self.text = {c.id: (c.title + "\n" + c.content) for c in chunks}
        self.entities = defaultdict(dict)
        self.graph = defaultdict(Counter)
        for cid, body in self.text.items():
            ents = sorted(extract_entities(body))
            for ent in ents:
                self.entities[ent][cid] = 1.0
            # The co-occurrence graph is quadratic: keep only the most specific
            # (longest) terms per chunk so a long Chinese section cannot explode it.
            graph_terms = sorted((e for e in ents if len(e) >= 4), key=len, reverse=True)[:12]
            for i, left in enumerate(graph_terms):
                for right in graph_terms[i + 1 :]:
                    self.graph[left][right] += 1
                    self.graph[right][left] += 1

    def search(self, query: str, limit: int = 50) -> list[RetrievalHit]:
        q_entities = extract_entities(query)
        if not q_entities or not self.entities:
            return []
        total = len(self.text) or 1
        expanded: dict[str, float] = {}
        for ent in q_entities:
            holders = self.entities.get(ent)
            if not holders:
                continue
            idf = math.log(1.0 + total / (1.0 + len(holders)))
            expanded[ent] = max(expanded.get(ent, 0.0), idf)
            for neighbour, count in self.graph.get(ent, Counter()).most_common(3):
                weight = idf * 0.4 * min(count, 3) / 3.0
                expanded[neighbour] = max(expanded.get(neighbour, 0.0), weight)
        scores: Counter[str] = Counter()
        for ent, weight in expanded.items():
            for cid in self.entities.get(ent, {}):
                scores[cid] += weight
        hits = [
            RetrievalHit(cid, _saturate(score), self.name, {"entities": round(score, 4)})
            for cid, score in scores.items()
        ]
        hits.sort(key=lambda h: h.explain["entities"], reverse=True)
        return hits[:limit]


class HashVectorRetriever:
    """Offline char-3gram hashing + cosine. Swap for a real embedding retriever."""

    name = "hash-vector"

    def __init__(self, dims: int = 512) -> None:
        self.dims = dims
        self.vectors: dict[str, dict[int, float]] = {}

    def _vector(self, text: str) -> dict[int, float]:
        norm = re.sub(r"\s+", " ", text.lower())
        vec: Counter[int] = Counter()
        for i in range(max(1, len(norm) - 2)):
            gram = norm[i : i + 3]
            if not gram.strip():
                continue
            bucket = int.from_bytes(hashlib.blake2b(gram.encode(), digest_size=4).digest(), "big") % self.dims
            vec[bucket] += 1.0
        length = math.sqrt(sum(v * v for v in vec.values())) or 1.0
        return {k: v / length for k, v in vec.items()}

    def index(self, chunks: list[ContextChunk]) -> None:
        self.vectors = {c.id: self._vector(c.title + "\n" + c.content) for c in chunks}

    def search(self, query: str, limit: int = 50) -> list[RetrievalHit]:
        q = self._vector(query)
        if not q or not self.vectors:
            return []
        hits: list[RetrievalHit] = []
        for cid, vec in self.vectors.items():
            if len(vec) > len(q):
                small, large = q, vec
            else:
                small, large = vec, q
            cosine = sum(value * large.get(key, 0.0) for key, value in small.items())
            if cosine > 0:
                hits.append(RetrievalHit(cid, cosine, self.name, {"cosine": round(cosine, 4)}))
        hits.sort(key=lambda h: h.explain["cosine"], reverse=True)
        return hits[:limit]


BUILTIN_RETRIEVERS: dict[str, Callable[[], Retriever]] = {
    "bm25": BM25Retriever,
    "entity": EntityRetriever,
    "hash-vector": HashVectorRetriever,
}


def load_plugin(spec: str) -> Retriever:
    """Load ``module:Class`` (or ``module.Class``); trusted code only."""
    module_name, sep, attr = spec.partition(":")
    if not sep:
        module_name, _, attr = spec.rpartition(".")
    if not module_name or not attr:
        raise ValueError(f"invalid retriever plugin spec: {spec!r} (expected module:Class)")
    module = importlib.import_module(module_name)
    factory = getattr(module, attr)
    instance = factory() if isinstance(factory, type) else factory
    if not hasattr(instance, "search") or not hasattr(instance, "index"):
        raise TypeError(f"{spec!r} does not implement Retriever.index/search")
    return instance


def build_factories(plugins: Iterable[str]) -> dict[str, Callable[[], Retriever]]:
    factories = dict(BUILTIN_RETRIEVERS)
    for spec in plugins:
        probe = load_plugin(spec)
        name = getattr(probe, "name", spec)
        factories[name] = lambda s=spec: load_plugin(s)
    return factories


class RetrievalPipeline:
    """Run several retrievers and fuse their scores.

    ``weighted`` averages calibrated scores (each retriever reports [0, 1]);
    ``rrf`` fuses ranks, robust when score scales are incomparable.
    """

    def __init__(self, retrievers: list[Retriever], config: RetrievalConfig | None = None):
        self.retrievers = retrievers
        self.config = config or RetrievalConfig(strategies=[r.name for r in retrievers])

    def index(self, chunks: list[ContextChunk]) -> None:
        for retriever in self.retrievers:
            retriever.index(chunks)

    def search(self, query: str, limit: int = 50) -> list[RetrievalHit]:
        if not self.retrievers:
            return []
        per: dict[str, list[RetrievalHit]] = {}
        for retriever in self.retrievers:
            per[retriever.name] = retriever.search(query, limit=limit)
        if len(self.retrievers) == 1:
            only = self.retrievers[0].name
            return per[only]

        weights = {r.name: float(self.config.weights.get(r.name, 1.0)) for r in self.retrievers}
        total_weight = sum(weights.values()) or 1.0
        fused: Counter[str] = Counter()
        explain: dict[str, dict[str, Any]] = defaultdict(dict)
        for name, hits in per.items():
            for rank, hit in enumerate(hits, start=1):
                if self.config.fusion == "rrf":
                    contribution = weights[name] / (self.config.rrf_k + rank)
                    scale = total_weight / (self.config.rrf_k + 1)
                    value = contribution / scale if scale else 0.0
                else:
                    value = weights[name] * hit.score / total_weight
                fused[hit.chunk_id] += value
                explain[hit.chunk_id][name] = {
                    "score": round(hit.score, 4),
                    "rank": rank,
                    "contribution": round(value, 4),
                }
        results = [
            RetrievalHit(cid, min(1.0, score), "fused", explain[cid])
            for cid, score in fused.items()
        ]
        results.sort(key=lambda h: h.score, reverse=True)
        return results[:limit]


def build_pipeline(
    config: RetrievalConfig,
    factories: dict[str, Callable[[], Retriever]] | None = None,
) -> RetrievalPipeline:
    factories = factories or build_factories(config.plugins)
    names = config.strategies or ["bm25"]
    retrievers: list[Retriever] = []
    for name in names:
        factory = factories.get(name)
        if factory is None:
            raise ValueError(
                f"unknown retrieval strategy: {name!r} (available: {sorted(factories)})"
            )
        retrievers.append(factory())
    return RetrievalPipeline(retrievers, config)
