"""Context sources. Each one turns a storage format into ContextChunks."""

from .base import Source, split_markdown
from .dsh import DshSessionSource, DshZstdSource
from .files import FilesSource
from .memory import MemorySource
from .session import SessionSource
from .skills import SkillsSource

SOURCE_TYPES = {
    "files": FilesSource,
    "memory": MemorySource,
    "session": SessionSource,
    "dsh_session": DshSessionSource,
    "dsh_zstd": DshZstdSource,
    "skills": SkillsSource,
}


def build_source(spec) -> Source:
    cls = SOURCE_TYPES.get(spec.type)
    if cls is None:
        raise ValueError(f"unknown source type: {spec.type!r} (expected one of {sorted(SOURCE_TYPES)})")
    return cls(spec)


__all__ = [
    "Source",
    "SOURCE_TYPES",
    "FilesSource",
    "MemorySource",
    "DshSessionSource",
    "DshZstdSource",
    "SessionSource",
    "SkillsSource",
    "build_source",
    "split_markdown",
]
