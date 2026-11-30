"""Build an SFT dataset whose target is a compressed context pack.

Input : a full context pack assembled by the engine.
Output: the same pack compressed to a small budget by a teacher.
Student: a small model that learns to do the compression itself, on-device.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable, Iterator

from ..engine import ContextEngine
from ..errors import ProtectionError
from ..ir import ContextBundle, Fidelity, Kind
from ..tokenizer import count_tokens
from .compress import StudentContextModel
from .integrity import verify_preservation

SYSTEM_PROMPT = (
    "You are a context distiller. You receive a CONTEXT PACK with provenance "
    "headers. Compress it to at most the requested budget. Preserve every "
    "provenance header, decision, constraint, number, path and identifier; drop "
    "redundancy and filler. Output only the compressed pack."
)


def auto_queries(engine: ContextEngine, limit: int = 64) -> list[str]:
    engine.ensure_index()
    seen: set[str] = set()
    queries: list[str] = []
    for chunk in engine.chunks:
        if chunk.kind not in (Kind.MEMORY, Kind.SKILL, Kind.DOC, Kind.INSTRUCTION):
            continue
        title = chunk.title.strip()
        if not title or title in seen:
            continue
        seen.add(title)
        queries.append(title)
        if len(queries) >= limit:
            break
    return queries


def build_records(
    engine: ContextEngine,
    queries: Iterable[str],
    teacher: StudentContextModel,
    target_tokens: int = 320,
    budget_tokens: int | None = None,
    limit: int | None = None,
    require_integrity: bool = False,
    include_exact: bool = False,
) -> Iterator[dict]:
    count = 0
    for query in queries:
        bundle = engine.assemble(query, budget_tokens=budget_tokens)
        exact = [p for p in bundle.chunks if p.chunk.fidelity is Fidelity.EXACT]
        if exact and not include_exact:
            # Skills/rules are protected: never turn them into a compression
            # target. Keep their index cards, drop their bodies.
            bundle = ContextBundle(
                query=bundle.query,
                chunks=[p for p in bundle.chunks if p.chunk.fidelity is not Fidelity.EXACT],
                budget_tokens=bundle.budget_tokens,
                used_tokens=sum(p.chunk.token_estimate + 12 for p in bundle.chunks if p.chunk.fidelity is not Fidelity.EXACT),
            )
        if not bundle.chunks:
            continue
        source = bundle.render()
        target = teacher.compress(source, target_tokens)
        if not target.strip():
            continue
        integrity = verify_preservation(source, target)
        if require_integrity and not integrity["ok"]:
            raise ProtectionError(
                f"compression of {query!r} lost protected content: "
                f"{integrity['missing_blocks']} block(s), {integrity['missing_fences']} fence(s)"
            )
        record = {
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": f"Budget: {target_tokens} tokens.\n\n{source}"},
                {"role": "assistant", "content": target},
            ],
            "meta": {
                "query": query,
                "teacher": getattr(teacher, "name", teacher.__class__.__name__),
                "chunk_ids": [p.chunk.id for p in bundle.chunks],
                "source_tokens": count_tokens(source),
                "target_tokens": count_tokens(target),
                "integrity": integrity,
                "exact_excluded": 0 if include_exact else len(exact),
            },
        }
        yield record
        count += 1
        if limit and count >= limit:
            return


def write_jsonl(records: Iterable[dict], path: str | Path) -> int:
    p = Path(path).expanduser()
    p.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with p.open("w", encoding="utf-8") as fh:
        for record in records:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
            n += 1
    return n
