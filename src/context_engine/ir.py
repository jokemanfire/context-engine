"""Unified intermediate representation.

Everything the model reads -- curated memory, skill manuals, session turns,
project docs -- is a *context chunk* with provenance, lifecycle and policy
metadata.  Differences between those artifacts are expressed here as data
(kind/scope/priority), never as separate storage or retrieval subsystems.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from .tokenizer import estimate_tokens


class Fidelity(str, Enum):
    """How much of a chunk may be rewritten when compressing a pack."""

    EXACT = "exact"          # byte-for-byte: skills, rules, code, facts
    STRUCTURED = "structured"  # headers/keys kept, prose may shrink
    COMPRESSIBLE = "compressible"  # prose, transcripts, background docs


class SourceClass(str, Enum):
    """Whether a source changes while the engine runs.

    ``STATIC`` content only changes when an operator edits it (project docs,
    instruction files, skill manuals): one index is enough, and a running engine
    never has to poll it. ``DYNAMIC`` content changes on its own (session logs
    that append, memory files the agent rewrites): a pack served long after
    indexing may be stale, so the caller decides when to refresh and can tell
    the two apart in ``/v1/sources`` and ``stats.by_class``.
    """

    STATIC = "static"
    DYNAMIC = "dynamic"


class Kind(str, Enum):
    INSTRUCTION = "instruction"
    MEMORY = "memory"
    SKILL = "skill"
    SESSION = "session"
    DOC = "doc"
    FACT = "fact"


DEFAULT_FIDELITY = {
    Kind.INSTRUCTION: Fidelity.EXACT,
    Kind.SKILL: Fidelity.EXACT,
    Kind.FACT: Fidelity.EXACT,
    Kind.MEMORY: Fidelity.STRUCTURED,
    Kind.DOC: Fidelity.COMPRESSIBLE,
    Kind.SESSION: Fidelity.COMPRESSIBLE,
}


@dataclass
class Provenance:
    source: str
    path: str | None = None
    locator: str | None = None
    mtime: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "path": self.path,
            "locator": self.locator,
            "mtime": self.mtime,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Provenance":
        return cls(
            source=data.get("source", "unknown"),
            path=data.get("path"),
            locator=data.get("locator"),
            mtime=data.get("mtime"),
        )


@dataclass
class ContextChunk:
    kind: Kind
    title: str
    content: str
    scope: str = "global"
    priority: float = 0.5
    tags: list[str] = field(default_factory=list)
    fidelity: Fidelity | str = ""
    group_id: str | None = None
    provenance: Provenance = field(default_factory=lambda: Provenance(source="unknown"))
    created_at: float | None = None
    updated_at: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    token_estimate: int = 0
    id: str = ""

    def __post_init__(self) -> None:
        if isinstance(self.kind, str):
            self.kind = Kind(self.kind)
        if not self.fidelity:
            self.fidelity = DEFAULT_FIDELITY[self.kind]
        elif isinstance(self.fidelity, str):
            self.fidelity = Fidelity(self.fidelity)
        if self.token_estimate <= 0:
            self.token_estimate = estimate_tokens(self.content)
        if not self.id:
            self.id = self._compute_id()

    def _compute_id(self) -> str:
        h = hashlib.sha256()
        for part in (
            self.kind.value,
            self.provenance.source,
            self.provenance.path or "",
            self.provenance.locator or "",
            self.title,
            self.content,
        ):
            h.update(part.encode("utf-8", "replace"))
            h.update(b"\x00")
        return "ctx_" + h.hexdigest()[:16]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind.value,
            "title": self.title,
            "content": self.content,
            "scope": self.scope,
            "priority": self.priority,
            "tags": list(self.tags),
            "fidelity": self.fidelity.value,
            "group_id": self.group_id,
            "provenance": self.provenance.to_dict(),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "metadata": self.metadata,
            "token_estimate": self.token_estimate,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ContextChunk":
        return cls(
            kind=Kind(data["kind"]),
            title=data.get("title", ""),
            content=data.get("content", ""),
            scope=data.get("scope", "global"),
            priority=float(data.get("priority", 0.5)),
            tags=list(data.get("tags", [])),
            fidelity=data.get("fidelity", ""),
            group_id=data.get("group_id"),
            provenance=Provenance.from_dict(data.get("provenance", {})),
            created_at=data.get("created_at"),
            updated_at=data.get("updated_at"),
            metadata=dict(data.get("metadata", {})),
            token_estimate=int(data.get("token_estimate", 0)),
            id=data.get("id", ""),
        )


@dataclass
class PackedChunk:
    chunk: ContextChunk
    score: float = 0.0
    explain: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"score": round(self.score, 4), "explain": self.explain, **self.chunk.to_dict()}


@dataclass
class ContextBundle:
    """A budgeted, provenance-carrying context pack ready for a model call."""

    query: str
    #: Identifier for feedback: a caller reports which chunks it used or
    #: rejected against this pack. Empty when evolution is disabled.
    pack_id: str = ""
    chunks: list[PackedChunk] = field(default_factory=list)
    budget_tokens: int = 2000
    used_tokens: int = 0
    dropped: list[dict[str, Any]] = field(default_factory=list)
    #: Chunk count and token cost per source class (`static` / `dynamic`), so a
    #: caller can see how much of the budget is operator-owned context and how
    #: much is runtime content that may be fresher or staler than it looks.
    by_class: dict[str, dict[str, int]] = field(default_factory=dict)
    violations: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    truncated: bool = False

    def __len__(self) -> int:
        return len(self.chunks)

    def render(self) -> str:
        lines = [
            '[context-pack] query="%s" budget=%d used=%d chunks=%d'
            % (self.query.replace('"', "'"), self.budget_tokens, self.used_tokens, len(self.chunks))
        ]
        for packed in self.chunks:
            c = packed.chunk
            location = c.provenance.path or c.provenance.source
            # Compact by default: the model needs provenance, not the absolute
            # path or the ranking score. Full provenance stays in to_dict().
            location = location.rsplit("/", 1)[-1]
            if c.provenance.locator:
                location = f"{location}#{c.provenance.locator}"
            marker = " !exact" if c.fidelity is Fidelity.EXACT else ""
            lines.append(f"--- [{c.kind.value}] {c.title} @ {location}{marker}")
            lines.append(c.content.strip())
        if self.truncated:
            lines.append("[...bundle truncated to fit budget]")
        return "\n".join(lines).strip() + "\n"

    def to_messages(self, system: str | None = None) -> list[dict[str, str]]:
        system = system or (
            "You are given a context pack assembled by a Context Engine. "
            "Use the parts relevant to the user request, and cite the chunk "
            "source path when you rely on a specific fact."
        )
        return [
            {"role": "system", "content": system},
            {"role": "user", "content": self.render()},
        ]

    def to_dict(self) -> dict[str, Any]:
        return {
            "query": self.query,
            **({"pack_id": self.pack_id} if self.pack_id else {}),
            "budget_tokens": self.budget_tokens,
            "used_tokens": self.used_tokens,
            "dropped": self.dropped,
            "violations": self.violations,
            "warnings": self.warnings,
            "truncated": self.truncated,
            "by_class": self.by_class,
            "chunks": [p.to_dict() for p in self.chunks],
            "text": self.render(),
        }
