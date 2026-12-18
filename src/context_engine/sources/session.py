"""Session transcripts (JSONL) as windowed context chunks."""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from ..ir import ContextChunk, Kind, Provenance, SourceClass
from .base import Source, read_text


def _ts(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value) / (1000.0 if value > 1e11 else 1.0)
    if isinstance(value, str):
        raw = value.replace("Z", "+00:00")
        try:
            return datetime.fromisoformat(raw).timestamp()
        except ValueError:
            return None
    return None


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text", "")))
            elif isinstance(item, str):
                parts.append(item)
        return "\n".join(p for p in parts if p)
    return ""


def _message(entry: dict[str, Any]) -> tuple[str, str, float | None]:
    if isinstance(entry.get("message"), dict):
        entry = entry["message"]
    role = str(entry.get("role") or entry.get("sender") or "unknown")
    text = _text_of(entry.get("content"))
    if not text:
        text = _text_of(entry.get("text"))
    return role, text, _ts(entry.get("timestamp") or entry.get("ts") or entry.get("created_at"))


class SessionSource(Source):
    type = "session"
    source_class = SourceClass.DYNAMIC

    def __init__(self, spec):
        super().__init__(spec)
        self.granularity = str(spec.options.get("granularity", "window"))
        self.supports_append = self.granularity == "line"
        self._line_counts: dict[str, int] = {}

    def _message_for(self, entry: dict[str, Any]) -> tuple[str, str, float | None] | None:
        """One chat turn from a log entry. Subclasses recognize other envelopes."""
        return _message(entry)

    def candidate_files(self) -> list[Path]:
        files: list[Path] = []
        for root in self.paths():
            if not root.exists():
                continue
            found = sorted(root.rglob("*.jsonl")) if root.is_dir() else [root]
            files.extend(p.resolve() for p in found)
        return files

    def scan(self, paths: Iterable[Path] | None = None) -> Iterable[ContextChunk]:
        window = int(self.spec.options.get("window", 6))
        max_chars = int(self.spec.options.get("max_chars", 2400))
        wanted = {Path(p).resolve() for p in paths} if paths is not None else None
        for path in self.candidate_files():
            if wanted is not None and path not in wanted:
                continue
            if self.granularity == "line":
                yield from self._scan_lines(path, offset=0, start_line=1)
            else:
                yield from self._scan_file(path, window, max_chars)

    def _scan_lines(self, path: Path, offset: int = 0, start_line: int = 1) -> Iterable[ContextChunk]:
        """One chunk per JSONL line; chunk ids stay stable when the file grows."""
        raw = b""
        try:
            if offset:
                with path.open("rb") as fh:
                    fh.seek(offset)
                    raw = fh.read()
            else:
                raw = path.read_bytes()
        except OSError:
            return
        try:
            mtime = path.stat().st_mtime
        except OSError:
            mtime = None
        text = raw.decode("utf-8", "replace")
        lines = text.splitlines()
        line_no = start_line
        for line in lines:
            stripped = line.strip()
            if not stripped:
                line_no += 1
                continue
            try:
                entry = json.loads(stripped)
            except json.JSONDecodeError:
                line_no += 1
                continue
            if not isinstance(entry, dict):
                line_no += 1
                continue
            parsed = self._message_for(entry)
            if parsed is None:
                line_no += 1
                continue
            role, body, stamp = parsed
            if body.strip():
                yield ContextChunk(
                    kind=Kind.SESSION,
                    title=f"{self._label(path)} / line {line_no}",
                    content=f"{role}: {body.strip()}",
                    scope=self.spec.scope,
                    priority=self.spec.priority,
                    tags=["session", "line", self._label(path)],
                    provenance=Provenance(source="session", path=str(path), locator=f"line:{line_no}", mtime=mtime),
                    created_at=stamp,
                    updated_at=stamp or mtime,
                    metadata={"granularity": "line", "line": line_no, "role": role, "file": path.name},
                )
            line_no += 1
        self._line_counts[str(path)] = line_no - 1

    def scan_append(self, path: Path, offset: int):
        start = self._line_counts.get(str(path), 0) + 1
        chunks = list(self._scan_lines(path, offset=offset, start_line=start))
        try:
            size = path.stat().st_size
        except OSError:
            size = offset
        return chunks, size

    def _scan_file(self, path: Path, window: int, max_chars: int) -> Iterable[ContextChunk]:
        yield from self._scan_text(path, read_text(path), window, max_chars)

    def _scan_text(self, path: Path, text: str, window: int, max_chars: int) -> Iterable[ContextChunk]:
        """Window already-decoded log text; ``_scan_file`` supplies the text."""
        turns: list[tuple[str, str, float | None]] = []
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(entry, dict):
                continue
            parsed = self._message_for(entry)
            if parsed is None:
                continue
            role, body, stamp = parsed
            if body.strip():
                turns.append((role, body.strip(), stamp))
        if not turns:
            return
        try:
            mtime = path.stat().st_mtime
        except OSError:
            mtime = None
        buf: list[tuple[str, str, float | None]] = []
        size = 0
        index = 0
        for turn in turns:
            if buf and (len(buf) >= window or size + len(turn[1]) > max_chars):
                index += 1
                yield self._chunk(path, index, buf, mtime)
                buf = []
                size = 0
            buf.append(turn)
            size += len(turn[1])
        if buf:
            index += 1
            yield self._chunk(path, index, buf, mtime)

    def _label(self, path: Path) -> str:
        """Stable human label for a log file; zstd logs are named after their dir."""
        return path.stem

    def _chunk(self, path: Path, index: int, turns: list[tuple[str, str, float | None]], mtime: float | None) -> ContextChunk:
        stamp = next((t[2] for t in reversed(turns) if t[2]), None)
        body = "\n\n".join(f"{role}: {text}" for role, text, _ in turns)
        title = f"{self._label(path)} / window {index}"
        return ContextChunk(
            kind=Kind.SESSION,
            title=title,
            content=body,
            scope=self.spec.scope,
            priority=self.spec.priority,
            tags=["session", self._label(path)],
            provenance=Provenance(source="session", path=str(path), locator=f"window {index}", mtime=mtime),
            created_at=turns[0][2],
            updated_at=stamp or mtime,
            metadata={"window": index, "turns": len(turns), "file": path.name},
        )
