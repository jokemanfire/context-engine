"""Cheap, dependency-free token estimation.

The engine must budget tokens without binding to one vendor tokenizer.  We use a
conservative mixed-script heuristic: one token per CJK character plus one token
per four remaining characters.  Swap in a real tokenizer through ``set_tokenizer``
when exactness matters.
"""

from __future__ import annotations

import math

_CJK_RANGES = (
    (0x3400, 0x4DBF),
    (0x4E00, 0x9FFF),
    (0xF900, 0xFAFF),
    (0x3040, 0x30FF),
    (0xAC00, 0xD7AF),
)


def is_cjk(ch: str) -> bool:
    cp = ord(ch)
    return any(lo <= cp <= hi for lo, hi in _CJK_RANGES)


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    cjk = sum(1 for ch in text if is_cjk(ch))
    other = len(text) - cjk
    return max(1, math.ceil(cjk + other / 4.0))


_tokenizer = None


def set_tokenizer(fn) -> None:
    """Install a custom ``str -> int`` estimator (e.g. tiktoken)."""
    global _tokenizer
    _tokenizer = fn


def count_tokens(text: str) -> int:
    if _tokenizer is not None:
        return int(_tokenizer(text))
    return estimate_tokens(text)


def truncate_to_tokens(text: str, budget: int) -> str:
    """Approximate truncation that respects CJK density."""
    if budget <= 0:
        return ""
    if estimate_tokens(text) <= budget:
        return text
    out = []
    used = 0.0
    for ch in text:
        cost = 1.0 if is_cjk(ch) else 0.25
        if used + cost > budget:
            break
        out.append(ch)
        used += cost
    return "".join(out).rstrip() + "\n[...truncated]"
