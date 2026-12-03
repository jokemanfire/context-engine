"""Curated memory files: MEMORY.md, USER.md, daily notes."""

from __future__ import annotations

from pathlib import Path
from typing import Iterable

from ..ir import ContextChunk, Kind, Provenance, SourceClass
from .base import Source, read_text, split_markdown


def _expand(paths: list[str]) -> list[Path]:
    files: list[Path] = []
    for raw in paths:
        p = Path(raw).expanduser().resolve()
        if p.is_dir():
            files.extend(sorted(p.glob("*.md")))
        elif p.is_file():
            files.append(p)
    return files


class MemorySource(Source):
    type = "memory"
    # The agent edits these files during a run.
    source_class = SourceClass.DYNAMIC

    def candidate_files(self) -> list[Path]:
        return _expand(self.spec.paths())

    def scan(self, paths: Iterable[Path] | None = None) -> Iterable[ContextChunk]:
        max_chars = int(self.spec.options.get("max_chars", 1600))
        wanted = {Path(p).resolve() for p in paths} if paths is not None else None
        for path in self.candidate_files():
            if wanted is not None and path not in wanted:
                continue
            text = read_text(path)
            if not text.strip():
                continue
            try:
                mtime = path.stat().st_mtime
            except OSError:
                mtime = None
            tags = ["memory"]
            priority = self.spec.priority
            name = path.name.lower()
            if name == "user.md":
                tags.append("profile")
                priority = max(priority, 0.85)
            elif name == "memory.md":
                tags.append("curated")
                priority = max(priority, 0.9)
            elif path.parent.name == "memory":
                tags.append("daily")
                priority = min(priority, 0.55)
            for heading, body in split_markdown(text, max_chars=max_chars):
                title = heading or path.stem
                if heading and path.name.lower() not in {"memory.md", "user.md"}:
                    title = f"{path.stem} / {heading}"
                yield ContextChunk(
                    kind=Kind.MEMORY,
                    title=title,
                    content=body,
                    scope=self.spec.scope,
                    priority=priority,
                    tags=list(tags),
                    provenance=Provenance(source="memory", path=str(path), locator=heading or None, mtime=mtime),
                    updated_at=mtime,
                    metadata={"file": path.name},
                )
