"""Generic text/document tree source."""

from __future__ import annotations

from pathlib import Path
from typing import Iterable

from ..ir import ContextChunk, Kind, Provenance
from .base import Source, read_text, split_markdown

_SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", "target", ".ctxe"}


class FilesSource(Source):
    type = "files"

    def scan(self) -> Iterable[ContextChunk]:
        exts = set(self.spec.options.get("extensions", [".md", ".txt", ".rst"]))
        max_chars = int(self.spec.options.get("max_chars", 1600))
        kind = Kind(self.spec.options.get("kind", "doc"))
        recursive = bool(self.spec.options.get("recursive", True))
        for root in self.paths():
            if not root.exists():
                continue
            candidates = root.rglob("*") if root.is_dir() else [root]
            for path in candidates:
                if not path.is_file() or path.suffix.lower() not in exts:
                    continue
                if any(part in _SKIP_DIRS for part in path.parts):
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
