"""Context Engine: one abstraction for every model-facing text artifact."""

from .ir import ContextBundle, ContextChunk, Fidelity, Kind, PackedChunk, Provenance
from .engine import ContextEngine
from .errors import ProtectionError
from .config import Config, EngineConfig, SourceSpec, load_config

__version__ = "0.1.0"

__all__ = [
    "ContextBundle",
    "ContextChunk",
    "ContextEngine",
    "Fidelity",
    "Kind",
    "PackedChunk",
    "Provenance",
    "ProtectionError",
    "Config",
    "EngineConfig",
    "SourceSpec",
    "load_config",
]
