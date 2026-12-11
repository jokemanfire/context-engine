"""DeepSeek Harness session logs as context chunks.

Each DSH session is an append-only JSONL file: one header line, then typed
events (`turn/start`, `user/message`, `assistant/message`, `turn/end`, ...).
Only message events carry model-visible text, so this source ignores the rest
and reuses the windowing of the generic session source.

DSH stores those logs Zstandard-compressed at
``<home>/sessions/<ws-slug>/session-<id>/session.v4.jsonl.zstd``. The default
backend setting is ``compression: 'zstd'``, so a plain ``dsh_session`` source
over ``*.jsonl`` silently indexes nothing. ``DshZstdSource`` reads the
compressed logs in place: no mirror directory, no separate sync step, and the
signature/replace machinery of ``SessionSource`` still drives incremental
refresh because ``candidate_files`` returns the ``.zstd`` paths themselves.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any, Iterable

from ..ir import ContextChunk
from .session import SessionSource, _text_of, _ts

DSH_MESSAGE_TYPES = frozenset({"user/message", "assistant/message", "system/message"})


class DshSessionSource(SessionSource):
    type = "dsh_session"

    def _message_for(self, entry: dict[str, Any]) -> tuple[str, str, float | None] | None:
        # The first line is the session header (id, cwd, version), not an event.
        if "type" not in entry and "version" in entry:
            return None
        if str(entry.get("type", "")) not in DSH_MESSAGE_TYPES:
            return None
        data = entry.get("data")
        if not isinstance(data, dict):
            return None
        role = str(data.get("role") or "unknown")
        text = _text_of(data.get("content"))
        if not text.strip():
            return None
        return role, text, _ts(entry.get("time"))


class DshZstdSource(DshSessionSource):
    """DSH session logs read straight out of ``*.jsonl.zstd``.

    ``zstd`` is shelled out once per changed file. The decompressed text never
    touches disk, and an unchanged log costs one ``stat`` call like any other
    source. When ``zstd`` is missing the files are skipped rather than raising,
    so a machine without the CLI keeps its plain ``*.jsonl`` sessions.
    """

    type = "dsh_zstd"
    supports_append = False

    def candidate_files(self) -> list[Path]:
        files: list[Path] = []
        for root in self.paths():
            if not root.exists():
                continue
            found = sorted(root.rglob("*.jsonl.zstd")) if root.is_dir() else [root]
            files.extend(p.resolve() for p in found)
        return files

    def _label(self, path: Path) -> str:
        # "session.v4.jsonl.zstd" says nothing; the parent directory is the id.
        name = path.name
        if name.startswith("session.") and path.parent.name.startswith("session-"):
            return path.parent.name
        return path.stem

    def _decompress(self, path: Path) -> str:
        try:
            proc = subprocess.run(
                ["zstd", "-dc", str(path)],
                capture_output=True,
                timeout=120,
            )
        except (OSError, subprocess.SubprocessError):
            return ""
        if proc.returncode != 0:
            return ""
        return proc.stdout.decode("utf-8", "replace")

    def scan(self, paths: Iterable[Path] | None = None) -> Iterable[ContextChunk]:
        window = int(self.spec.options.get("window", 6))
        max_chars = int(self.spec.options.get("max_chars", 2400))
        wanted = {Path(p).resolve() for p in paths} if paths is not None else None
        for path in self.candidate_files():
            if wanted is not None and path not in wanted:
                continue
            text = self._decompress(path)
            if text:
                yield from self._scan_text(path, text, window, max_chars)

    def _scan_file(self, path: Path, window: int, max_chars: int) -> Iterable[ContextChunk]:
        text = self._decompress(path)
        if text:
            yield from self._scan_text(path, text, window, max_chars)
