"""Near-duplicate suppression across context sources.

The same fact often appears in MEMORY.md, a daily note and a session summary.
One pack should carry it once, from the highest-scoring source.
"""

from __future__ import annotations

import re
import zlib

from .ir import PackedChunk

_NORM = re.compile(r"\s+")


def _shingles(text: str, size: int = 5) -> set[int]:
    norm = _NORM.sub(" ", text.lower()).strip()
    if len(norm) <= size:
        return {zlib.crc32(norm.encode())} if norm else set()
    # crc32 keeps the hash deterministic and ~15x cheaper than blake2b here;
    # collision behaviour at threshold 0.85 is unchanged.
    return {zlib.crc32(norm[i : i + size].encode()) for i in range(0, len(norm) - size + 1)}


def jaccard(a: set[int], b: set[int]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    return inter / float(len(a) + len(b) - inter)


def _cannot_match(la: int, lb: int, threshold: float) -> bool:
    """|a ∩ b| <= min(la, lb), so jaccard <= min/max — skip anything below it."""
    hi, lo = (la, lb) if la >= lb else (lb, la)
    return hi == 0 or lo / float(hi) < threshold


def dedupe(ranked: list[PackedChunk], threshold: float = 0.85) -> tuple[list[PackedChunk], list[dict]]:
    kept: list[PackedChunk] = []
    dropped: list[dict] = []
    fingerprints: list[set[int]] = []
    for item in ranked:
        fp = _shingles(item.chunk.content)
        duplicate_of = None
        for other, other_fp in zip(kept, fingerprints):
            if _cannot_match(len(fp), len(other_fp), threshold):
                continue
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
