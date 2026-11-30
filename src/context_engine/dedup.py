"""Near-duplicate suppression across context sources.

The same fact often appears in MEMORY.md, a daily note and a session summary.
One pack should carry it once, from the highest-scoring source.
"""

from __future__ import annotations

import hashlib
import re

from .ir import PackedChunk

_NORM = re.compile(r"\s+")


def _shingles(text: str, size: int = 5) -> set[int]:
    norm = _NORM.sub(" ", text.lower()).strip()
    if len(norm) <= size:
        return {hash(norm)} if norm else set()
    out = set()
    for i in range(0, len(norm) - size + 1):
        out.add(int.from_bytes(hashlib.blake2b(norm[i : i + size].encode(), digest_size=4).digest(), "big"))
    return out


def jaccard(a: set[int], b: set[int]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    return inter / float(len(a) + len(b) - inter)


def dedupe(ranked: list[PackedChunk], threshold: float = 0.85) -> tuple[list[PackedChunk], list[dict]]:
    kept: list[PackedChunk] = []
    dropped: list[dict] = []
    fingerprints: list[set[int]] = []
    for item in ranked:
        fp = _shingles(item.chunk.content)
        duplicate_of = None
        for other, other_fp in zip(kept, fingerprints):
            if jaccard(fp, other_fp) >= threshold:
                duplicate_of = other.chunk.id
                break
        if duplicate_of:
            dropped.append(
                {
                    "id": item.chunk.id,
                    "title": item.chunk.title,
                    "reason": "duplicate",
                    "duplicate_of": duplicate_of,
                }
            )
            continue
        kept.append(item)
        fingerprints.append(fp)
    return kept, dropped
