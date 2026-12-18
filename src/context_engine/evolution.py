"""Opt-in self-evolution of retrieval policy.

The engine can learn per-kind prior weights from feedback on assembled packs:
which chunks a caller actually used, cited, edited, or rejected. This is
deliberately narrow and off by default (`[evolution] enabled = false`):

* only the ranker's per-kind weights move, never code, prompts, memory files,
  or skills;
* every change produces a version with its sample count and is written
  atomically, keeping the previous versions for rollback;
* promotion is explicit (`/v1/evolution/promote`), with a minimum sample gate;
* feedback is external (the caller says what it used), not the model grading
  itself.

Nothing here runs unless the operator turns it on.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .ir import Kind

SIGNALS = ("used", "cited", "edited", "rejected")
MAX_HISTORY = 5


class EvolutionDisabled(RuntimeError):
    """Feedback or promotion was requested while evolution is off."""


class EvolutionError(ValueError):
    """A feedback or promotion request the store cannot honour."""


@dataclass
class EvolutionConfig:
    enabled: bool = False
    min_samples: int = 20
    ema_alpha: float = 0.2
    max_step: float = 0.2
    max_events: int = 5000
    path: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "EvolutionConfig":
        cfg = cls()
        if "enabled" in data:
            cfg.enabled = bool(data["enabled"])
        if "min_samples" in data:
            cfg.min_samples = max(1, int(data["min_samples"]))
        if "ema_alpha" in data:
            cfg.ema_alpha = min(1.0, max(0.0, float(data["ema_alpha"])))
        if "max_step" in data:
            cfg.max_step = min(1.0, max(0.0, float(data["max_step"])))
        if "max_events" in data:
            cfg.max_events = max(1, int(data["max_events"]))
        if data.get("path"):
            cfg.path = str(data["path"])
        return cfg

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "min_samples": self.min_samples,
            "ema_alpha": self.ema_alpha,
            "max_step": self.max_step,
            "max_events": self.max_events,
            **({"path": self.path} if self.path else {}),
        }


@dataclass
class EvolutionState:
    version: int = 0
    samples: int = 0
    kind_weights: dict[str, float] = field(default_factory=dict)
    history: list[dict[str, Any]] = field(default_factory=list)
    updated_at: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "samples": self.samples,
            "kind_weights": self.kind_weights,
            "history": self.history,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "EvolutionState":
        return cls(
            version=int(data.get("version", 0)),
            samples=int(data.get("samples", 0)),
            kind_weights={str(k): float(v) for k, v in (data.get("kind_weights") or {}).items()},
            history=list(data.get("history") or []),
            updated_at=data.get("updated_at"),
        )


class EvolutionStore:
    """Feedback log plus versioned, promotable kind weights."""

    def __init__(self, config: EvolutionConfig, base_weights: dict[str, float]):
        self.config = config
        self.base_weights = {str(k): float(v) for k, v in base_weights.items()}
        self._lock = threading.Lock()
        self.state = EvolutionState(kind_weights=dict(self.base_weights))
        self.events: list[dict[str, Any]] = []
        self._load()

    # -- persistence ------------------------------------------------------
    def path(self) -> Path | None:
        if not self.config.path:
            return None
        return Path(self.config.path).expanduser()

    def _load(self) -> None:
        path = self.path()
        if path is None or not path.is_file():
            return
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            self.state = EvolutionState.from_dict(payload.get("state") or {})
            self.events = list(payload.get("events") or [])
            if not self.state.kind_weights:
                self.state.kind_weights = dict(self.base_weights)
        except (OSError, ValueError, TypeError):
            # A broken state file must not stop the engine: start clean and
            # keep the evidence on disk until the next successful promote.
            self.state = EvolutionState(kind_weights=dict(self.base_weights))
            self.events = []

    def _write(self) -> None:
        path = self.path()
        if path is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"state": self.state.to_dict(), "events": self.events}
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".evolution-", suffix=".json")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    # -- feedback ---------------------------------------------------------
    def record(self, pack: dict[str, Any], used: Iterable[str], rejected: Iterable[str], signal: str) -> dict[str, Any]:
        if not self.config.enabled:
            raise EvolutionDisabled("evolution is disabled ([evolution] enabled = false)")
        if signal not in SIGNALS:
            raise EvolutionError(f"signal must be one of {', '.join(SIGNALS)}")
        used = [str(cid) for cid in used]
        rejected = [str(cid) for cid in rejected]
        unknown = [cid for cid in used + rejected if cid not in pack.get("chunks", {})]
        if unknown:
            raise EvolutionError(f"chunks not in pack {pack['id']}: {', '.join(sorted(set(unknown))[:5])}")
        event = {
            "pack_id": pack["id"],
            "query": pack.get("query", ""),
            "used": used,
            "rejected": rejected,
            "signal": signal,
            "kinds": {cid: pack["chunks"][cid] for cid in used + rejected},
            "ts": time.time(),
        }
        with self._lock:
            self.events.append(event)
            if len(self.events) > self.config.max_events:
                del self.events[: len(self.events) - self.config.max_events]
            self.state.samples = len(self.events)
            self._write()
        return {"recorded": True, "samples": self.state.samples, "signal": signal}

    # -- learning ---------------------------------------------------------
    def _candidate(self) -> tuple[dict[str, float], dict[str, dict[str, float]]]:
        used: dict[str, int] = {}
        rejected: dict[str, int] = {}
        for event in self.events:
            for cid in event.get("used", []):
                kind = event.get("kinds", {}).get(cid)
                if kind:
                    used[kind] = used.get(kind, 0) + 1
            for cid in event.get("rejected", []):
                kind = event.get("kinds", {}).get(cid)
                if kind:
                    rejected[kind] = rejected.get(kind, 0) + 1
        total_used = sum(used.values())
        total_rejected = sum(rejected.values())
        stats: dict[str, dict[str, float]] = {}
        weights = dict(self.state.kind_weights or self.base_weights)
        if total_used + total_rejected == 0:
            return weights, stats
        mean_rate = total_used / float(total_used + total_rejected)
        alpha = self.config.ema_alpha
        for kind, base in self.base_weights.items():
            u = used.get(kind, 0)
            r = rejected.get(kind, 0)
            if u + r == 0:
                stats[kind] = {"used": 0, "rejected": 0, "rate": None}
                continue
            # Laplace smoothing keeps a single sample from swinging the weight.
            rate = (u + 1.0) / (u + r + 2.0)
            stats[kind] = {"used": u, "rejected": r, "rate": round(rate, 4)}
            target = base * (rate / mean_rate)
            current = weights.get(kind, base)
            stepped = current + alpha * (target - current)
            low = current * (1.0 - self.config.max_step) if self.config.max_step < 1 else 0.0
            high = current * (1.0 + self.config.max_step)
            weights[kind] = round(min(3.0, max(0.05, min(high, max(low, stepped)))), 4)
        return weights, stats

    def preview(self) -> dict[str, Any]:
        if not self.config.enabled:
            raise EvolutionDisabled("evolution is disabled ([evolution] enabled = false)")
        weights, stats = self._candidate()
        return {
            "enabled": True,
            "samples": self.state.samples,
            "min_samples": self.config.min_samples,
            "ready": self.state.samples >= self.config.min_samples,
            "current": dict(self.state.kind_weights),
            "candidate": weights,
            "stats": stats,
        }

    def promote(self) -> dict[str, Any]:
        if not self.config.enabled:
            raise EvolutionDisabled("evolution is disabled ([evolution] enabled = false)")
        if self.state.samples < self.config.min_samples:
            raise EvolutionError(
                f"need at least {self.config.min_samples} feedback samples, have {self.state.samples}"
            )
        weights, stats = self._candidate()
        with self._lock:
            previous = {
                "version": self.state.version,
                "kind_weights": dict(self.state.kind_weights),
                "samples": self.state.samples,
                "promoted_at": self.state.updated_at,
            }
            self.state.version += 1
            self.state.kind_weights = weights
            self.state.updated_at = time.time()
            self.state.history = ([previous] + self.state.history)[:MAX_HISTORY]
            self._write()
        return {
            "enabled": True,
            "version": self.state.version,
            "samples": self.state.samples,
            "kind_weights": dict(self.state.kind_weights),
            "stats": stats,
        }

    def snapshot(self) -> dict[str, Any]:
        return {
            "enabled": self.config.enabled,
            "version": self.state.version,
            "samples": self.state.samples,
            "min_samples": self.config.min_samples,
            "kind_weights": dict(self.state.kind_weights),
            "history": list(self.state.history),
            "updated_at": self.state.updated_at,
            **({"path": str(self.path())} if self.path() else {}),
        }


def kind_names() -> list[str]:
    return [kind.value for kind in Kind]
