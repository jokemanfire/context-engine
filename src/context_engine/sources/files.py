"""Generic text/document tree source."""

from __future__ import annotations

from pathlib import Path
from typing import Iterable

from ..ir import ContextChunk, Kind, Provenance, SourceClass
from .base import Source, read_text, split_markdown

_SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", "target", ".ctxe"}


class FilesSource(Source):
    type = "files"
    source_class = SourceClass.STATIC

    def _exts(self) -> set[str]:
        return set(self.spec.options.get("extensions", [".md", ".txt", ".rst"]))

    def _accept(self, path: Path) -> bool:
        return (
            path.is_file()
            and path.suffix.lower() in self._exts()
            and not any(part in _SKIP_DIRS for part in path.parts)
        )

    def candidate_files(self) -> list[Path]:
        files: list[Path] = []
        for root in self.paths():
            if not root.exists():
                continue
            candidates = root.rglob("*") if root.is_dir() else [root]
            files.extend(p.resolve() for p in candidates if self._accept(p))
        return files

    def scan(self, paths: Iterable[Path] | None = None) -> Iterable[ContextChunk]:
        max_chars = int(self.spec.options.get("max_chars", 1600))
        kind = Kind(self.spec.options.get("kind", "doc"))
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
            for heading, body in split_markdown(text, max_chars=max_chars):
                title = f"{path.stem} / {heading}" if heading else path.stem
                yield ContextChunk(
                    kind=kind,
                    title=title,
                    content=body,
                    scope=self.spec.scope,
                    priority=self.spec.priority,
                    tags=list(self.spec.options.get("tags", [])),
                    provenance=Provenance(source="files", path=str(path), locator=heading or None, mtime=mtime),
                    updated_at=mtime,
                    metadata={"file": path.name, "ext": path.suffix},
                )
