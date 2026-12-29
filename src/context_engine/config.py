"""Config model + TOML loading and the `openclaw` preset."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:  # Python >= 3.11
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python 3.10
    import tomli as tomllib  # type: ignore[no-redef]

from .compressors import CompressSpec
from .evolution import EvolutionConfig
from .ir import SourceClass
from .style_evolution.config import StyleEvolutionConfig
from .rank import DEFAULT_KIND_WEIGHTS, DEFAULT_MIX
from .retrieval import RetrievalConfig

#: `class` values a source spec may carry. `auto` defers to the adapter.
SOURCE_CLASS_AUTO = "auto"
SOURCE_CLASSES = (SOURCE_CLASS_AUTO, SourceClass.STATIC.value, SourceClass.DYNAMIC.value)


def normalize_source_class(value: Any, where: str = "sources") -> str:
    """Validate a configured source class; ``auto`` means "adapter default"."""
    text = str(value).strip().lower() if value is not None else SOURCE_CLASS_AUTO
    if text not in SOURCE_CLASSES:
        raise ValueError(
            f"{where}: class must be one of {', '.join(SOURCE_CLASSES)} (got {value!r})"
        )
    return text


@dataclass
class SourceSpec:
    type: str
    path: str | list[str] | None = None
    scope: str = "global"
    priority: float = 0.5
    #: `static`, `dynamic`, or `auto` (the adapter decides). This is the
    #: interface-level split between inputs that only change when an operator
    #: edits them and inputs that change while the engine runs.
    source_class: str = SOURCE_CLASS_AUTO
    options: dict[str, Any] = field(default_factory=dict)

    def paths(self) -> list[str]:
        if self.path is None:
            return []
        if isinstance(self.path, str):
            return [self.path]
        return [str(p) for p in self.path]

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": self.type,
            "path": self.path,
            "scope": self.scope,
            "priority": self.priority,
            "class": self.source_class,
            "options": self.options,
        }

    def to_toml(self) -> str:
        lines = ["[[sources]]", f'type = "{self.type}"']
        if isinstance(self.path, list):
            rendered = ", ".join('"%s"' % _esc(p) for p in self.path)
            lines.append(f"path = [{rendered}]")
        elif self.path:
            lines.append(f'path = "{_esc(self.path)}"')
        lines.append(f'scope = "{_esc(self.scope)}"')
        lines.append(f"priority = {float(self.priority):.2f}")
        lines.append(f'class = "{_esc(self.source_class)}"')
        for key, value in self.options.items():
            if isinstance(value, bool):
                lines.append(f"{key} = {'true' if value else 'false'}")
            elif isinstance(value, (int, float)):
                lines.append(f"{key} = {value}")
            elif isinstance(value, list):
                lines.append(f"{key} = [{', '.join(repr(v) for v in value)}]")
            else:
                lines.append(f'{key} = "{_esc(str(value))}"')
        return "\n".join(lines) + "\n"


def _rebase(path: str | list[str] | None, base: Path) -> str | list[str] | None:
    if path is None:
        return None
    if isinstance(path, list):
        return [_rebase_one(p, base) for p in path]
    return _rebase_one(path, base)


def _rebase_one(raw: str, base: Path) -> str:
    p = Path(raw).expanduser()
    if not p.is_absolute():
        p = base / p
    return str(p)


def _esc(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


@dataclass
class EngineConfig:
    budget_tokens: int = 2000
    dup_threshold: float = 0.85
    half_life_days: float = 30.0
    kind_weights: dict[str, float] = field(default_factory=lambda: dict(DEFAULT_KIND_WEIGHTS))
    mix: dict[str, float] = field(default_factory=lambda: dict(DEFAULT_MIX))
    retrieval: RetrievalConfig = field(default_factory=RetrievalConfig)
    auto_refresh: bool = False
    #: When true, the automatic refresh also rescans static sources. Off by
    #: default: static content only changes when an operator edits it, so a
    #: search-time rescan of it is wasted work (a stack with no dynamic source
    #: still refreshes everything).
    auto_refresh_static: bool = False
    refresh_interval_seconds: float = 2.0
    #: Optional SQLite file that caches the last published chunk list, so a
    #: restart only rescans files whose (mtime, size) changed.
    cache_path: str | None = None
    # How many ranked chunks assemble() feeds into near-duplicate suppression.
    # The greedy packer can never place more than budget/12 chunks, so deduping
    # the whole corpus is wasted O(n^2) work on large indexes (local patch).
    dedupe_candidates: int = 400
    # Where compressed context originals are kept so they can be restored.
    # Empty disables the archive (compress stays one-way, like upstream).
    archive_dir: str = ""
    # Which backend compresses (heuristic | llm | command | checkpoint path).
    compress: CompressSpec = field(default_factory=CompressSpec)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "EngineConfig":
        cfg = cls()
        for key in ("budget_tokens", "dup_threshold", "half_life_days"):
            if key in data:
                setattr(cfg, key, float(data[key]) if key != "budget_tokens" else int(data[key]))
        if "dedupe_candidates" in data:
            cfg.dedupe_candidates = int(data["dedupe_candidates"])
        if "archive_dir" in data:
            cfg.archive_dir = str(data["archive_dir"])
        if isinstance(data.get("compress"), dict):
            cfg.compress = CompressSpec.from_dict(data["compress"])
        if "auto_refresh" in data:
            cfg.auto_refresh = bool(data["auto_refresh"])
        if "auto_refresh_static" in data:
            cfg.auto_refresh_static = bool(data["auto_refresh_static"])
        if "refresh_interval_seconds" in data:
            cfg.refresh_interval_seconds = float(data["refresh_interval_seconds"])
        if data.get("cache_path"):
            cfg.cache_path = str(data["cache_path"])
        if isinstance(data.get("kind_weights"), dict):
            cfg.kind_weights.update({str(k): float(v) for k, v in data["kind_weights"].items()})
        if isinstance(data.get("mix"), dict):
            cfg.mix.update({str(k): float(v) for k, v in data["mix"].items()})
        if isinstance(data.get("retrieval"), dict):
            cfg.retrieval = RetrievalConfig.from_dict(data["retrieval"])
        return cfg

    def to_dict(self) -> dict[str, Any]:
        return {
            "budget_tokens": self.budget_tokens,
            "dup_threshold": self.dup_threshold,
            "half_life_days": self.half_life_days,
            "kind_weights": self.kind_weights,
            "mix": self.mix,
            "retrieval": self.retrieval.to_dict(),
            "auto_refresh": self.auto_refresh,
            "auto_refresh_static": self.auto_refresh_static,
            "refresh_interval_seconds": self.refresh_interval_seconds,
            "dedupe_candidates": self.dedupe_candidates,
            "archive_dir": self.archive_dir,
            "compress": self.compress.to_dict(),
            **({"cache_path": self.cache_path} if self.cache_path else {}),
        }


@dataclass
class Config:
    sources: list[SourceSpec] = field(default_factory=list)
    engine: EngineConfig = field(default_factory=EngineConfig)
    #: Opt-in self-evolution of the ranker's per-kind weights. Disabled by
    #: default; nothing is learned or promoted until `enabled = true`.
    evolution: EvolutionConfig = field(default_factory=EvolutionConfig)
    #: Style self-evolution: learn the user's speaking style from DSH session
    #: logs and mirror a managed block into AGENTS.md. Disabled by default.
    style_evolution: StyleEvolutionConfig = field(default_factory=StyleEvolutionConfig)
    name: str = "context-engine"
    path: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any], path: str | None = None) -> "Config":
        base = Path(path).expanduser().resolve().parent if path else None
        sources: list[SourceSpec] = []
        known = set(SourceSpec.__dataclass_fields__)
        for item in data.get("sources", []):
            # Options are written flat by `to_toml` (`window = 6`, `kind =
            # "doc"`) and may also come from a nested `[sources.options]` table;
            # both forms must survive a write/read round-trip.
            options = dict(item.get("options") or {})
            options.update({
                k: v for k, v in item.items() if k not in known and k != "class"
            })
            fields = {k: v for k, v in item.items() if k in known and k != "options"}
            # `class` is the TOML spelling of `source_class` (`class` is a
            # Python keyword, so the dataclass field cannot use it).
            fields["source_class"] = normalize_source_class(item.get("class"), "sources")
            spec = SourceSpec(**fields, options=options)
            if base is not None:
                spec.path = _rebase(spec.path, base)
            sources.append(spec)
        engine = EngineConfig.from_dict(data.get("engine", {}))
        if isinstance(data.get("retrieval"), dict):
            engine.retrieval = RetrievalConfig.from_dict(data["retrieval"])
        evolution = EvolutionConfig.from_dict(data.get("evolution") or {})
        if evolution.path and base is not None:
            evolution.path = _rebase(evolution.path, base)
        style_evolution = StyleEvolutionConfig.from_dict(data.get("style_evolution") or {})
        if base is not None:
            if style_evolution.session_root:
                style_evolution.session_root = str(_rebase_one(style_evolution.session_root, base))
            if style_evolution.out_dir:
                style_evolution.out_dir = str(_rebase_one(style_evolution.out_dir, base))
            if style_evolution.agents_file:
                style_evolution.agents_file = str(_rebase_one(style_evolution.agents_file, base))
        return cls(
            sources=sources,
            engine=engine,
            evolution=evolution,
            style_evolution=style_evolution,
            name=data.get("name", "context-engine"),
            path=path,
        )

    def to_toml(self) -> str:
        lines = [
            "# Context Engine config -- one entry per context source.",
            "# kind is decided by the source adapter; scope/priority are policy.",
            f'name = "{_esc(self.name)}"',
            "",
            "[engine]",
            f"budget_tokens = {int(self.engine.budget_tokens)}",
            f"dup_threshold = {self.engine.dup_threshold:.2f}",
            f"half_life_days = {self.engine.half_life_days:.1f}",
            f"auto_refresh = {'true' if self.engine.auto_refresh else 'false'}",
            f"auto_refresh_static = {'true' if self.engine.auto_refresh_static else 'false'}",
            f"refresh_interval_seconds = {self.engine.refresh_interval_seconds:.1f}",
            *([f'cache_path = "{_esc(self.engine.cache_path)}"'] if self.engine.cache_path else []),
            "",
            "[engine.kind_weights]",
        ]
        for kind, weight in self.engine.kind_weights.items():
            lines.append(f'{kind} = {float(weight):.2f}')
        lines.append("")
        lines.append("[engine.mix]")
        for key, value in self.engine.mix.items():
            lines.append(f"{key} = {float(value):.2f}")
        lines.append("")
        lines.append("[retrieval]")
        rendered = ", ".join('"%s"' % _esc(s) for s in self.engine.retrieval.strategies)
        lines.append(f"strategies = [{rendered}]")
        lines.append(f'fusion = "{_esc(self.engine.retrieval.fusion)}"')
        lines.append(f"rrf_k = {int(self.engine.retrieval.rrf_k)}")
        if self.engine.retrieval.plugins:
            plugins = ", ".join('"%s"' % _esc(p) for p in self.engine.retrieval.plugins)
            lines.append(f"plugins = [{plugins}]")
        if self.engine.retrieval.weights:
            lines.append("")
            lines.append("[retrieval.weights]")
            for name, weight in self.engine.retrieval.weights.items():
                lines.append(f"{name} = {float(weight):.2f}")
        lines.append("")
        lines.append("[evolution]")
        lines.append(f"enabled = {'true' if self.evolution.enabled else 'false'}")
        lines.append(f"min_samples = {int(self.evolution.min_samples)}")
        lines.append(f"ema_alpha = {self.evolution.ema_alpha:.2f}")
        lines.append(f"max_step = {self.evolution.max_step:.2f}")
        if self.evolution.path:
            lines.append(f'path = "{_esc(self.evolution.path)}"')
        lines.append("")
        lines.append(self.style_evolution.to_toml().rstrip())
        lines.append("")
        for spec in self.sources:
            lines.append(spec.to_toml())
        return "\n".join(lines).rstrip() + "\n"


def _workspace_home() -> str:
    env = os.environ.get("CONTEXT_ENGINE_HOME")
    if env:
        return env
    return os.environ.get("OPENCLAW_WORKSPACE") or str(Path.home() / ".openclaw" / "workspace")


def openclaw_preset(home: str | None = None) -> Config:
    """Preset for an OpenClaw-style workspace.

    Memory files, skill manuals, docs and session logs are all present; the
    engine treats them as four sources of the same abstraction.
    """
    home = str(Path(home).expanduser()) if home else _workspace_home()
    workspace = Path(home)
    sources = [
        SourceSpec(
            type="memory",
            path=[
                str(workspace / "MEMORY.md"),
                str(workspace / "USER.md"),
                str(workspace / "memory"),
            ],
            priority=0.6,
        ),
        SourceSpec(
            type="files",
            path=[str(workspace / "AGENTS.md"), str(workspace / "SOUL.md")],
            priority=0.8,
            options={"kind": "instruction", "tags": ["workspace"]},
        ),
        SourceSpec(
            type="skills",
            path=[
                str(Path.home() / ".openclaw" / "agents" / "main" / "agent" / "workshop-skills"),
                str(Path.home() / ".openclaw" / "plugin-skills"),
            ],
            priority=0.8,
        ),
        SourceSpec(
            type="session",
            path=[str(Path.home() / ".openclaw" / "agents" / "main" / "sessions")],
            priority=0.45,
            options={"window": 6},
        ),
    ]
    return Config(name="openclaw-workspace", sources=sources, engine=EngineConfig(budget_tokens=4000))


def _dsh_home(root: str | None = None) -> Path:
    """DSH deployment root: the directory that holds the session-log root."""
    if root:
        return Path(root).expanduser()
    env = os.environ.get("DSH_HOME")
    return Path(env).expanduser() if env else Path.home() / ".dsh"


def dsh_preset(root: str | None = None, workspace: str | None = None) -> Config:
    """Preset for a DeepSeek Harness deployment.

    DSH keeps one append-only JSONL log per session under a configured root and
    loads AGENTS.md / CLAUDE.md from the workspace. Sessions must use
    ``compression: "none"`` (the backend default is Zstandard), otherwise this
    source skips them.
    """
    deployment = _dsh_home(root)
    workspace_path = Path(
        workspace or os.environ.get("DSH_WORKSPACE") or Path.cwd()
    ).expanduser()
    sources = [
        SourceSpec(
            type="files",
            path=[str(workspace_path / "AGENTS.md"), str(workspace_path / "CLAUDE.md")],
            priority=0.85,
            options={"kind": "instruction", "tags": ["dsh"]},
        ),
        SourceSpec(
            type="files",
            path=[str(workspace_path / "docs")],
            priority=0.5,
            options={"kind": "doc", "tags": ["dsh"]},
        ),
        SourceSpec(
            type="dsh_session",
            path=[str(deployment / "sessions")],
            priority=0.45,
            options={"window": 6},
        ),
    ]
    return Config(name="dsh-deployment", sources=sources, engine=EngineConfig(budget_tokens=4000))


def default_config(root: str | Path = ".") -> Config:
    root = Path(root).expanduser()
    sources: list[SourceSpec] = []
    memory: list[str] = []
    for name in ("MEMORY.md", "USER.md"):
        if (root / name).exists():
            memory.append(str(root / name))
    if (root / "memory").is_dir():
        memory.append(str(root / "memory"))
    if memory:
        sources.append(SourceSpec(type="memory", path=memory, priority=0.6))
    docs_dir = root / "docs"
    sources.append(SourceSpec(type="files", path=str(docs_dir if docs_dir.is_dir() else root), priority=0.5))
    if (root / "skills").is_dir():
        sources.append(SourceSpec(type="skills", path=str(root / "skills"), priority=0.8))
    return Config(name=root.name or "context-engine", sources=sources)


def load_config(path: str | Path | None = None, root: str | Path = ".") -> Config:
    if path:
        p = Path(path).expanduser()
        with p.open("rb") as fh:
            data = tomllib.load(fh)
        return Config.from_dict(data, path=str(p))
    for candidate in ("context-engine.toml", ".context-engine.toml"):
        p = Path(root).expanduser() / candidate
        if p.is_file():
            with p.open("rb") as fh:
                return Config.from_dict(tomllib.load(fh), path=str(p))
    return default_config(root)
