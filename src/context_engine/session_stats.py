"""Provider-reported prompt-cache statistics from DSH session logs.

Prefix caching is the difference between a long session that stays cheap and
one that re-bills its whole history every turn. The provider reports the truth
per request — ``cacheReadTokens`` / ``cacheWriteTokens`` — and DSH persists it
inside every ``assistant/message`` event, so the hit rate is measurable after
the fact instead of being a claim.

This module is read-only over ``<dsh home>/sessions``: it never touches the
engine index, and it is what makes "did that compaction cost me the cache?"
answerable.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Iterator


@dataclass
class UsageSample:
    session: str
    time: float
    input_tokens: int = 0
    cache_read: int = 0
    cache_write: int = 0
    output_tokens: int = 0

    @property
    def billed_prompt(self) -> int:
        return self.input_tokens + self.cache_read

    @property
    def hit_rate(self) -> float:
        return (self.cache_read / self.billed_prompt) if self.billed_prompt else 0.0


@dataclass
class SessionCacheReport:
    session: str
    samples: list[UsageSample] = field(default_factory=list)

    @property
    def requests(self) -> int:
        return len(self.samples)

    @property
    def cache_read(self) -> int:
        return sum(s.cache_read for s in self.samples)

    @property
    def billed_prompt(self) -> int:
        return sum(s.billed_prompt for s in self.samples)

    @property
    def hit_rate(self) -> float:
        return (self.cache_read / self.billed_prompt) if self.billed_prompt else 0.0

    @property
    def last_hit_rate(self) -> float:
        return self.samples[-1].hit_rate if self.samples else 0.0

    @property
    def prefix_breaks(self) -> int:
        """Requests that billed a full prompt right after a cached one.

        A cached read going to zero means the prefix changed: new session,
        model switch, system prompt edit, or a compaction that rewrote history.
        """
        breaks = 0
        for prev, cur in zip(self.samples, self.samples[1:]):
            if prev.cache_read > 0 and cur.cache_read == 0 and cur.billed_prompt > 0:
                breaks += 1
        return breaks


def _read_text(path: Path) -> str:
    if path.suffix == ".zstd":
        try:
            proc = subprocess.run(["zstd", "-dc", str(path)], capture_output=True, timeout=120)
        except (OSError, subprocess.SubprocessError):
            return ""
        return proc.stdout.decode("utf-8", "replace") if proc.returncode == 0 else ""
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _usage_of(entry: dict) -> dict | None:
    """DSH puts provider usage on ``data.usage`` of an ``assistant/message``."""
    data = entry.get("data")
    if not isinstance(data, dict):
        return None
    usage = data.get("usage")
    if isinstance(usage, dict):
        return usage
    message = data.get("message")
    if isinstance(message, dict):
        usage = message.get("usage")
        return usage if isinstance(usage, dict) else None
    return None


def iter_samples(path: Path) -> Iterator[UsageSample]:
    text = _read_text(path)
    if not text:
        return
    session = path.parent.name if path.parent.name.startswith("session-") else path.stem
    for line in text.splitlines():
        line = line.strip()
        if not line or '"usage"' not in line:
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if entry.get("type") != "assistant/message":
            continue
        usage = _usage_of(entry)
        if not usage:
            continue
        read = int(usage.get("cacheReadTokens") or 0)
        write = int(usage.get("cacheWriteTokens") or 0)
        prompt = int(usage.get("inputTokens") or 0)
        if read + write + prompt <= 0:
            continue
        yield UsageSample(
            session=session,
            time=float(entry.get("time") or 0) / 1000.0,
            input_tokens=prompt + write,
            cache_read=read,
            cache_write=write,
            output_tokens=int(usage.get("outputTokens") or 0),
        )


def session_logs(home: str | Path, days: float | None = None) -> list[Path]:
    root = Path(home).expanduser() / "sessions"
    if not root.is_dir():
        return []
    files: list[Path] = []
    for path in list(root.rglob("*.jsonl.zstd")) + list(root.rglob("*.jsonl")):
        if days is not None:
            try:
                import time as _time

                if _time.time() - path.stat().st_mtime > days * 86400:
                    continue
            except OSError:
                continue
        files.append(path)
    return sorted(files)


def cache_report(
    home: str | Path,
    days: float | None = 7.0,
    limit: int = 10,
) -> dict:
    """Aggregate provider-reported cache hits across recent sessions."""
    reports: dict[str, SessionCacheReport] = {}
    for path in session_logs(home, days):
        for sample in iter_samples(path):
            reports.setdefault(sample.session, SessionCacheReport(sample.session)).samples.append(sample)
    for report in reports.values():
        report.samples.sort(key=lambda s: s.time)

    all_samples = [s for r in reports.values() for s in r.samples]
    total_read = sum(s.cache_read for s in all_samples)
    total_billed = sum(s.billed_prompt for s in all_samples)
    ranked = sorted(reports.values(), key=lambda r: r.requests, reverse=True)[:limit]
    return {
        "sessions": len(reports),
        "requests": len(all_samples),
        "cache_read_tokens": total_read,
        "billed_prompt_tokens": total_billed,
        "hit_rate": round(total_read / total_billed, 4) if total_billed else 0.0,
        "prefix_breaks": sum(r.prefix_breaks for r in reports.values()),
        "top_sessions": [
            {
                "session": r.session,
                "requests": r.requests,
                "hit_rate": round(r.hit_rate, 4),
                "last_hit_rate": round(r.last_hit_rate, 4),
                "cache_read_tokens": r.cache_read,
                "billed_prompt_tokens": r.billed_prompt,
                "prefix_breaks": r.prefix_breaks,
            }
            for r in ranked
        ],
    }
