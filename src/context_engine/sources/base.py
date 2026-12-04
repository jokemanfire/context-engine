"""Shared source protocol and markdown chunking."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable

from ..ir import ContextChunk, SourceClass

_HEADING = re.compile(r"^(#{1,4})\s+(.*\S)\s*$")


def split_markdown(text: str, max_chars: int = 1600) -> list[tuple[str, str]]:
    """Split markdown into (heading, body) sections, packing to ``max_chars``."""
    sections: list[tuple[str, str]] = []
    heading = ""
    buf: list[str] = []

    def flush() -> None:
        body = "\n".join(buf).strip()
        if body:
            sections.append((heading, body))
        buf.clear()

    for line in text.splitlines():
        match = _HEADING.match(line)
        if match:
            flush()
            heading = match.group(2).strip()
        else:
            buf.append(line)
    flush()

    out: list[tuple[str, str]] = []
    for head, body in sections:
        if len(body) <= max_chars:
            out.append((head, body))
            continue
        current = ""
        for para in re.split(r"\n\s*\n", body):
            para = para.strip()
            if not para:
                continue
            if len(para) > max_chars:
                if current:
                    out.append((head, current.strip()))
                    current = ""
                for i in range(0, len(para), max_chars):
                    out.append((head, para[i : i + max_chars]))
                continue
            if current and len(current) + len(para) + 2 > max_chars:
                out.append((head, current.strip()))
                current = para
            else:
                current = f"{current}\n\n{para}" if current else para
        if current.strip():
            out.append((head, current.strip()))
    return out


def read_text(path: Path, limit: int = 1_000_000) -> str:
    try:
        if path.stat().st_size > limit:
            return ""
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


class Source:
    type = "base"
    supports_append = False
    #: Static unless the adapter says otherwise: content that changes while
    #: the engine runs (sessions, agent-written memory) must declare DYNAMIC.
    source_class = SourceClass.STATIC

    def __init__(self, spec):
        self.spec = spec

    def scan(self, paths: Iterable[Path] | None = None) -> Iterable[ContextChunk]:  # pragma: no cover
        raise NotImplementedError

    def candidate_files(self) -> list[Path]:  # pragma: no cover - interface
        """Every file this source could emit chunks from (for change detection)."""
        raise NotImplementedError

    def scan_append(self, path: Path, offset: int):  # pragma: no cover - optional
        """Return (new_chunks, consumed_offset) for bytes appended since ``offset``.

        Only sources that can produce stable, append-only chunks set
        ``supports_append = True``. The engine falls back to a full file rescan
        for everything else.
        """
        raise NotImplementedError

    def paths(self) -> list[Path]:
        return [Path(p).expanduser().resolve() for p in self.spec.paths()]
