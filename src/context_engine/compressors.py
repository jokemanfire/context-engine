"""Compressor selection: one config table, several interchangeable backends.

Compression quality is a model question, not a code question. This module turns
"which compressor" into configuration:

```toml
[engine.compress]
model = "llm"                      # heuristic | llm | command | <transformers checkpoint>
base_url = "https://api.deepseek.com"
model_name = "deepseek-chat"
api_key_env = "DEEPSEEK_API_KEY"
fallback = "heuristic"             # run this when the model breaks the contract
```

``heuristic`` is the extractive baseline that ships with the repository: fast,
dependency-free, and honest about keeping ~28% of the facts on dense documents.
``llm`` and ``command`` hand the work to a real model; both are wrapped in
:class:`~.distill.llm.GuardedCompressor` so a model that drops an ``!exact``
section or a code fence falls back (or raises) instead of shipping a lossy pack.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class CompressSpec:
    model: str = "heuristic"
    base_url: str = "https://api.deepseek.com"
    model_name: str = "deepseek-chat"
    api_key_env: str = "DEEPSEEK_API_KEY"
    command: list[str] = field(default_factory=list)
    timeout: float = 60.0
    fallback: str = ""
    allow_overflow: bool = False

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "CompressSpec":
        spec = cls()
        for key, value in (data or {}).items():
            if key in ("command",):
                spec.command = [str(v) for v in (value or [])]
            elif key in ("timeout",):
                spec.timeout = float(value)
            elif key in ("allow_overflow",):
                spec.allow_overflow = bool(value)
            elif hasattr(spec, key):
                setattr(spec, key, str(value))
        return spec

    def to_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "base_url": self.base_url,
            "model_name": self.model_name,
            "api_key_env": self.api_key_env,
            "command": list(self.command),
            "timeout": self.timeout,
            "fallback": self.fallback,
            "allow_overflow": self.allow_overflow,
        }


def _raw(spec: CompressSpec, model: str):
    """Build one raw backend, or None for the extractive baseline.

    The imports are lazy: ``distill`` imports the engine (through its dataset
    helper), and the engine imports this module for its config, so a top-level
    import here closes a cycle.
    """
    from .distill.compress import TransformersStudent
    from .distill.llm import CommandStudent, LlmStudent

    if model in ("", "heuristic", "extractive", "baseline"):
        return None
    if model == "llm":
        return LlmStudent(
            base_url=spec.base_url,
            model=spec.model_name,
            api_key_env=spec.api_key_env,
            timeout=spec.timeout,
        )
    if model == "command":
        return CommandStudent(spec.command, timeout=spec.timeout)
    # Anything else is treated as a distilled checkpoint path (upstream behaviour).
    return TransformersStudent(model, allow_overflow=spec.allow_overflow)


def build_compressor(spec: CompressSpec | None, model: str | None = None):
    """Return a compressor honouring ``spec`` (``model`` overrides the backend)."""
    from .distill.compress import HeuristicStudent
    from .distill.llm import GuardedCompressor

    spec = spec or CompressSpec()
    chosen = model or spec.model
    raw = _raw(spec, chosen)
    if raw is None:
        return HeuristicStudent(allow_overflow=spec.allow_overflow)
    fallback = None
    if spec.fallback:
        fallback = HeuristicStudent(allow_overflow=spec.allow_overflow) if spec.fallback in (
            "heuristic", "extractive", "baseline", ""
        ) else _raw(spec, spec.fallback)
    return GuardedCompressor(raw, fallback=fallback, allow_overflow=spec.allow_overflow)
