"""Relevance + policy scoring for context chunks.

One scorer serves every kind of context: lexical relevance (BM25-lite, CJK
aware), a per-kind prior, recency decay and explicit priority.  Tuning the
prior is a config change, not a new retrieval subsystem.
"""

from __future__ import annotations

import math
import re
import time
from collections import Counter

from .ir import ContextChunk, Kind, PackedChunk

_WORD = re.compile(r"[a-z0-9_]+")
_CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]+")

DEFAULT_KIND_WEIGHTS = {
    Kind.INSTRUCTION.value: 1.0,
    Kind.MEMORY.value: 0.9,
    Kind.FACT.value: 0.85,
    Kind.SKILL.value: 0.8,
    Kind.DOC.value: 0.6,
    Kind.SESSION.value: 0.5,
}

DEFAULT_MIX = {"relevance": 0.45, "kind": 0.25, "recency": 0.15, "priority": 0.15}


def tokenize(text: str) -> list[str]:
    lowered = text.lower()
    tokens = _WORD.findall(lowered)
    for run in _CJK.findall(text):
        tokens.extend(run)
        if len(run) > 1:
            tokens.extend(run[i : i + 2] for i in range(len(run) - 1))
    return tokens


def bm25(query_tokens: list[str], docs_tokens: list[list[str]], k1: float = 1.5, b: float = 0.75) -> list[float]:
    n = len(docs_tokens)
    if n == 0 or not query_tokens:
        return [0.0] * n
    avgdl = sum(len(d) for d in docs_tokens) / n or 1.0
    df: Counter[str] = Counter()
    for doc in docs_tokens:
        df.update(set(doc))
    q = set(query_tokens)
    scores: list[float] = []
    for doc in docs_tokens:
        tf = Counter(doc)
        length = len(doc) or 1
        score = 0.0
        for term in q:
            if term not in df:
                continue
            idf = math.log(1.0 + (n - df[term] + 0.5) / (df[term] + 0.5))
            score += idf * tf[term] * (k1 + 1) / (tf[term] + k1 * (1 - b + b * length / avgdl))
        scores.append(score)
    return scores


class Ranker:
    def __init__(self, kind_weights: dict[str, float] | None = None, mix: dict[str, float] | None = None,
                 half_life_days: float = 30.0):
        self.kind_weights = dict(DEFAULT_KIND_WEIGHTS)
        if kind_weights:
            self.kind_weights.update({str(k): float(v) for k, v in kind_weights.items()})
        self.mix = dict(DEFAULT_MIX)
        if mix:
            self.mix.update({str(k): float(v) for k, v in mix.items()})
        self.half_life_days = max(0.1, float(half_life_days))

    def score(
        self,
        query: str,
        chunks: list[ContextChunk],
        now: float | None = None,
        relevance: dict[str, float] | None = None,
    ) -> list[PackedChunk]:
        """Blend retrieval relevance with context policy.

        ``relevance`` comes from the pluggable retrieval pipeline and is already
        in [0, 1]. When omitted, BM25 is computed here for backwards compatibility
        with direct ``Ranker`` callers.
        """
        now = time.time() if now is None else now
        q_tokens = tokenize(query)
        if relevance is None:
            docs = [tokenize(c.title + "\n" + c.content) for c in chunks]
            raw = bm25(q_tokens, docs)
            # Absolute saturation, not batch normalisation: a weak-only match
            # must not look like a perfect match just because it is the best one.
            relevance = {c.id: rel / (rel + 1.0) for c, rel in zip(chunks, raw)}
        packed: list[PackedChunk] = []
        for chunk in chunks:
            rel = relevance.get(chunk.id, 0.0)
            relevance_score = min(1.0, max(0.0, rel))
            kind_w = self.kind_weights.get(chunk.kind.value, 0.5)
            stamp = chunk.updated_at or chunk.provenance.mtime
            if stamp:
                age_days = max(0.0, (now - float(stamp)) / 86400.0)
                recency = 0.5 ** (age_days / self.half_life_days)
            else:
                recency = 0.5
            priority = min(1.0, max(0.0, chunk.priority))
            if not q_tokens:
                score = 0.4 * kind_w + 0.3 * recency + 0.3 * priority
            else:
                m = self.mix
                score = (
                    m["relevance"] * relevance_score
                    + m["kind"] * kind_w
                    + m["recency"] * recency
                    + m["priority"] * priority
                )
            packed.append(PackedChunk(chunk=chunk, score=round(score, 6)))
        packed.sort(key=lambda p: p.score, reverse=True)
        return packed
