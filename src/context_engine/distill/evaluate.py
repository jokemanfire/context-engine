"""Cheap, reproducible checks for a compressed context pack."""

from __future__ import annotations

import re

from ..tokenizer import count_tokens

_FACT = re.compile(r"\d+(?:\.\d+)?%?|`[^`]+`|[A-Za-z][A-Za-z0-9_.+-]{2,}")


def key_facts(text: str) -> set[str]:
    return {m.group(0).lower() for m in _FACT.finditer(text)}


def evaluate_compression(original: str, compressed: str) -> dict:
    src_tokens = count_tokens(original)
    out_tokens = count_tokens(compressed)
    facts = key_facts(original)
    kept = facts & key_facts(compressed)
    return {
        "source_tokens": src_tokens,
        "compressed_tokens": out_tokens,
        "compression_ratio": round(out_tokens / src_tokens, 4) if src_tokens else 0.0,
        "facts_total": len(facts),
        "facts_kept": len(kept),
        "fact_recall": round(len(kept) / len(facts), 4) if facts else 1.0,
    }
