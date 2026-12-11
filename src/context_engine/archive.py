"""Compressed-context archive: the half of compression a packer usually loses.

``compress(text, max_tokens)`` is a one-way door. You hand the model a shorter
text, the original is gone, and the next turn cannot get it back. That is the
gap behind "compress" being a tool you call once and never trust: a lossy
summary with no way home.

This archive closes it:

* :meth:`Archive.put` stores the **original verbatim**, content-addressed by the
  sha256 of its bytes, and records what it cost before and after.
* :meth:`Archive.get` returns that original, so ``decompress(id)`` restores it
  byte-for-byte — the compressed text is a *view*, not the only copy.
* :meth:`Archive.search` ranks archived originals with the same BM25 + CJK
  tokenisation the main index uses, so content that was compressed away can
  still be found later ("what did I drop when I compressed that?").

Storage is one ``.json`` per entry plus the text beside it, under
``<archive_dir>/<id>.json`` / ``.txt``. It is deliberately plain files: greppable,
copyable, and safe to delete.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from .rank import bm25, tokenize
from .tokenizer import count_tokens


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]


@dataclass
class ArchiveEntry:
    id: str
    created: float
    source_tokens: int
    compressed_tokens: int
    query: str = ""
    model: str = "heuristic"
    tags: list[str] = field(default_factory=list)
    path: str = ""

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "created": self.created,
            "source_tokens": self.source_tokens,
            "compressed_tokens": self.compressed_tokens,
            "query": self.query,
            "model": self.model,
            "tags": list(self.tags),
            "path": self.path,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "ArchiveEntry":
        return cls(
            id=str(data["id"]),
            created=float(data.get("created", 0.0)),
            source_tokens=int(data.get("source_tokens", 0)),
            compressed_tokens=int(data.get("compressed_tokens", 0)),
            query=str(data.get("query", "")),
            model=str(data.get("model", "heuristic")),
            tags=[str(t) for t in data.get("tags") or []],
            path=str(data.get("path", "")),
        )

    @property
    def ratio(self) -> float:
        if not self.source_tokens:
            return 0.0
        return self.compressed_tokens / float(self.source_tokens)


class Archive:
    """Content-addressed store of pre-compression originals."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).expanduser()
        self.root.mkdir(parents=True, exist_ok=True)

    # -- paths -----------------------------------------------------------
    def _meta_path(self, entry_id: str) -> Path:
        return self.root / f"{entry_id}.json"

    def _text_path(self, entry_id: str) -> Path:
        return self.root / f"{entry_id}.txt"

    # -- write -----------------------------------------------------------
    def put(
        self,
        text: str,
        *,
        compressed: str | None = None,
        query: str = "",
        model: str = "heuristic",
        tags: Iterable[str] = (),
    ) -> tuple[ArchiveEntry, bool]:
        """Store ``text`` and return ``(entry, created)``.

        Identical text is stored once (content-addressed): re-compressing the
        same conversation does not grow the archive.
        """
        entry_id = _digest(text)
        meta_path = self._meta_path(entry_id)
        existing = None
        if meta_path.exists():
            try:
                existing = ArchiveEntry.from_dict(json.loads(meta_path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                existing = None  # damaged entry: rewrite it below
        if existing is not None:
            # Same original text compressed again (perhaps by another model):
            # keep the entry identity, refresh what the run actually produced.
            if compressed is not None:
                existing.compressed_tokens = count_tokens(compressed)
            if model:
                existing.model = model
            if query:
                existing.query = query
            if tags:
                existing.tags = [str(t) for t in tags]
            tmp = meta_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(existing.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(meta_path)
            return existing, False
        entry = ArchiveEntry(
            id=entry_id,
            created=time.time(),
            source_tokens=count_tokens(text),
            compressed_tokens=count_tokens(compressed) if compressed is not None else 0,
            query=query,
            model=model,
            tags=[str(t) for t in tags],
            path=str(self._text_path(entry_id)),
        )
        self._text_path(entry_id).write_text(text, encoding="utf-8")
        tmp = meta_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(entry.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(meta_path)
        return entry, True

    # -- read ------------------------------------------------------------
    def get(self, entry_id: str) -> ArchiveEntry | None:
        meta_path = self._meta_path(entry_id)
        if not meta_path.exists():
            return None
        try:
            return ArchiveEntry.from_dict(json.loads(meta_path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return None

    def text(self, entry_id: str) -> str:
        path = self._text_path(entry_id)
        if not path.exists():
            return ""
        return path.read_text(encoding="utf-8", errors="replace")

    def entries(self) -> list[ArchiveEntry]:
        out: list[ArchiveEntry] = []
        for path in sorted(self.root.glob("*.json")):
            try:
                out.append(ArchiveEntry.from_dict(json.loads(path.read_text(encoding="utf-8"))))
            except (OSError, ValueError):
                continue
        out.sort(key=lambda e: e.created, reverse=True)
        return out

    def search(self, query: str, limit: int = 5) -> list[tuple[ArchiveEntry, float]]:
        """BM25 over archived originals, using the main index's tokeniser."""
        q = tokenize(query)
        entries = self.entries()
        if not q or not entries:
            return []
        docs = [tokenize(self.text(e.id)) for e in entries]
        raw = bm25(q, docs)
        scored = [(e, score) for e, score in zip(entries, raw) if score > 0]
        scored.sort(key=lambda item: item[1], reverse=True)
        return scored[:limit]

    def stats(self) -> dict:
        entries = self.entries()
        return {
            "root": str(self.root),
            "entries": len(entries),
            "source_tokens": sum(e.source_tokens for e in entries),
            "compressed_tokens": sum(e.compressed_tokens for e in entries),
            "bytes": sum(p.stat().st_size for p in self.root.glob("*.txt")),
        }


def compress_and_store(
    archive: "Archive",
    text: str,
    *,
    compressed: str | None = None,
    max_tokens: int = 400,
    model: str = "heuristic",
    query: str = "",
    allow_overflow: bool = False,
    tags: Iterable[str] = (),
) -> dict:
    """Compress ``text`` and keep the original, so the result stays reversible.

    Returns ``{"id", "created", "text", "metrics", "source_tokens",
    "compressed_tokens", "restorable"}``. The import of the student model is
    lazy on purpose: ``distill.compress`` pulls the compression pipeline, and the
    archive is useful without it.
    """
    from .distill.compress import load_student
    from .distill.evaluate import evaluate_compression

    if compressed is None:
        student = load_student(model, allow_overflow=allow_overflow)
        compressed = student.compress(text, max_tokens)
    entry, created = archive.put(text, compressed=compressed, query=query, model=model, tags=tags)
    return {
        "id": entry.id,
        "created": created,
        "text": compressed,
        "metrics": evaluate_compression(text, compressed),
        "source_tokens": entry.source_tokens,
        "compressed_tokens": entry.compressed_tokens,
        "ratio": round(entry.ratio, 4),
        "restorable": True,
    }
