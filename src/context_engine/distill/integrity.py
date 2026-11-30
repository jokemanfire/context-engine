"""Verify that compression did not touch protected context."""

from __future__ import annotations

import re

_EXACT_HEADER = re.compile(r"^--- \[[a-z]+\] .* !exact$")


def protected_blocks(text: str) -> list[str]:
    """Body text of every ``!exact`` section, in document order."""
    blocks: list[str] = []
    current: list[str] = []
    inside = False
    for line in text.splitlines():
        if line.startswith("[context-pack]") or line.startswith("--- ["):
            if inside and current:
                blocks.append("\n".join(current).strip())
            current = []
            inside = bool(_EXACT_HEADER.match(line))
        elif inside:
            current.append(line)
    if inside and current:
        blocks.append("\n".join(current).strip())
    return [b for b in blocks if b]


def code_fences(text: str) -> list[str]:
    return re.findall(r"```.*?```", text, re.S)


def verify_preservation(original: str, compressed: str) -> dict:
    blocks = protected_blocks(original)
    fences = code_fences(original)
    missing_blocks = [b for b in blocks if b not in compressed]
    missing_fences = [f for f in fences if f not in compressed]
    examples = [b[:120] for b in (missing_blocks + missing_fences)[:3]]
    return {
        "ok": not missing_blocks and not missing_fences,
        "protected_blocks": len(blocks),
        "missing_blocks": len(missing_blocks),
        "code_fences": len(fences),
        "missing_fences": len(missing_fences),
        "missing_examples": examples,
    }
