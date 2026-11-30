"""Context Engine: one abstraction for every model-facing text artifact."""

from .ir import ContextBundle, ContextChunk, Kind, PackedChunk, Provenance
from .engine import ContextEngine
from .config import Config, EngineConfig, SourceSpec, load_config

__version__ = "0.1.0"

__all__ = [
    "ContextBundle",
    "ContextChunk",
    "ContextEngine",
    "Kind",
    "PackedChunk",
    "Provenance",
    "Config",
    "EngineConfig",
    "SourceSpec",
    "load_config",
]
