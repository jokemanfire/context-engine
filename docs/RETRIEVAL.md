# Retrieval is a plugin surface

## Why

BM25 and dense vectors fail in different, complementary ways:

- **BM25** matches tokens. It misses paraphrase and synonyms, and a rare exact
  identifier can be drowned by a long document.
- **Vectors** match distributional similarity. They blur `ctx_engine` and
  `ctx-engine`, lose exact paths and versions, and cannot say *why* two chunks
  are related.
- **Neither** represents entities and relations. "Which chunks talk about the
  same component, person or file?" is not a similarity question.

So retrieval is not one hard-coded algorithm. The engine defines a small
contract, ships three baselines, and lets a deployment plug in its own channel.

## Contract

```python
class Retriever(Protocol):
    name: str

    def index(self, chunks: list[ContextChunk]) -> None: ...

    def search(self, query: str, limit: int = 50) -> list[RetrievalHit]: ...
```

Rules:

1. `search` returns scored `chunk_id`s only — no ranking policy, no budgeting.
2. Scores must be calibrated in `[0, 1]`, not min-max normalized per batch. A
   weak-only match must not look perfect just because it is the best one.
3. `index` may precompute anything; it is called once per engine index build.
4. A retriever must be deterministic for a fixed corpus and query.

Policy — kind prior, recency, priority, token budget — stays in `Ranker` and
`Engine.assemble`. That is what keeps every interface consistent.

## Built-ins

| name | signal | strength | weakness |
|---|---|---|---|
| `bm25` | token overlap, CJK unigrams+bigrams | exact terms, names, paths | no paraphrase |
| `entity` | regex identifiers/paths/versions + CJK runs and 2-4 char n-grams + co-occurrence graph, one-hop expansion | exact identifiers, files, Chinese phrases; explains association | no typed relations, no alias resolution |
| `hash-vector` | char-3gram hashing + cosine | offline semantic-ish fuzzy match | not a real embedding; no word semantics |

`entity` is the answer to "BM25/vector can't do entity-level association": it
builds `entity -> chunks` and `entity <-> entity` maps. A query entity is
expanded one hop, with idf weighting and a 0.4 discount for neighbours. If the
query has no extractable entity, it abstains instead of guessing.

## Fusion

Configure two or more strategies:

```toml
[retrieval]
strategies = ["bm25", "entity"]
fusion = "weighted"        # weighted | rrf
rrf_k = 60

[retrieval.weights]
bm25 = 1.0
entity = 0.6
```

- `weighted`: `Σ w_i * score_i / Σ w_i`. Use when each channel reports a
  calibrated `[0,1]` score.
- `rrf`: `Σ w_i / (k + rank_i)`, normalized by the theoretical best `Σ w_i / (k+1)`.
  Use when score scales are incomparable.

`ctxe search ... --explain` (and `PackedChunk.explain` over HTTP/MCP) shows each
channel's score, rank and contribution, so fusion is debuggable rather than
magic.

## Plugging in a real embedding model

```python
# mypkg/retrieval.py
from context_engine.ir import ContextChunk
from context_engine.retrieval import RetrievalHit


class EmbeddingRetriever:
    name = "embedding"

    def __init__(self, model="BAAI/bge-small-zh-v1.5"):
        from sentence_transformers import SentenceTransformer
        self.model = SentenceTransformer(model)
        self.vectors = {}

    def index(self, chunks: list[ContextChunk]) -> None:
        texts = [c.title + "\n" + c.content for c in chunks]
        vectors = self.model.encode(texts, normalize_embeddings=True)
        self.vectors = {c.id: v for c, v in zip(chunks, vectors)}

    def search(self, query: str, limit: int = 50) -> list[RetrievalHit]:
        q = self.model.encode([query], normalize_embeddings=True)[0]
        hits = [
            RetrievalHit(cid, max(0.0, float(q @ vec)), self.name)
            for cid, vec in self.vectors.items()
        ]
        hits.sort(key=lambda h: h.score, reverse=True)
        return hits[:limit]
```

```toml
[retrieval]
strategies = ["bm25", "entity", "embedding"]
plugins = ["mypkg.retrieval:EmbeddingRetriever"]
```

Load it once per pipeline build. The engine constructs a fresh instance per
configured pipeline and calls `index()`; do lazy model loading inside `index` if
startup latency matters.

Runtime registration is also supported:

```python
engine.register_retriever("my-signal", MyRetriever)
hits = engine.search("...", strategies=["bm25", "my-signal"])
```

## Security

A plugin is arbitrary Python imported from `module:Class`. There is no sandbox.
Only load code you would run directly. Config files are trusted input; do not
accept `plugins` from an untrusted HTTP request.

## Current limits

- Entity extraction is regex-based; no NER model, no alias resolution
  (`ctx_engine` and `Context Engine` are different entities today).
- The entity graph is co-occurrence, not typed relations.
- No cross-encoder reranker yet; that would be another retriever with
  `index()` caching candidates.
- `hash-vector` is a placeholder to prove the channel, not a semantic model.
