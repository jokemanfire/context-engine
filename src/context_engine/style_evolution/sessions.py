"""Read the user's own turns out of DSH session logs.

A DSH session log is append-only JSONL (optionally zstd compressed). The
``user/message`` envelope is reused for reminders, synapse wake-ups, scheduled
prompts and skill catalogs, so only records whose ``data.source.kind`` is
``"user"`` are the user's real words. Everything else must stay out of the
style profile: learning "you are an AI assistant..." as the user's voice
would be actively wrong.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path
from typing import Any, Iterator

# Signals that the "user" message is really an injected prompt, not a person.
NOISE_PREFIXES = (
    "[SYNAPSE",
    "<system-reminder",
    "<acp",
    "<available_skills",
    "[Compressed conversation",
    "# ",
    "```",
)

SECRET_RE = re.compile(
    r"(api[_-]?key\s*[:=]|password\s*[:=]|passwd\s*[:=]|secret\s*[:=]|token\s*[:=]|sk-[A-Za-z0-9]{10,})",
    re.I,
)


def is_style_sample(text: str, *, max_chars: int = 600) -> bool:
    """True when ``text`` reads like something the user actually typed."""
    t = text.strip()
    if len(t) < 4 or len(t) > max_chars:
        return False
    if t.startswith(NOISE_PREFIXES):
        return False
    if "```" in t or "http://" in t or "https://" in t:
        return False
    if SECRET_RE.search(t):
        return False
    if t.startswith((">", "|")):
        return False
    if t.count("\n") > 12:
        return False
    return True


def candidate_files(root: Path) -> list[Path]:
    if root.is_file():
        return [root.resolve()]
    if not root.is_dir():
        return []
    return sorted(
        p.resolve()
        for p in root.rglob("*")
        if p.is_file() and (p.name.endswith(".jsonl") or p.name.endswith(".jsonl.zstd"))
    )


def file_signature(path: Path) -> tuple[float, int] | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return stat.st_mtime, stat.st_size


def read_log(path: Path) -> str:
    path = path.resolve()
    if path.name.endswith(".zstd"):
        try:
            proc = subprocess.run(
                ["zstd", "-dc", "--", str(path)],
                capture_output=True,
                timeout=120,
            )
        except (OSError, subprocess.SubprocessError):
            return ""
        if proc.returncode != 0:
            return ""
        return proc.stdout.decode("utf-8", "replace")
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict) and isinstance(part.get("text"), str):
                if part.get("type") in (None, "text"):
                    parts.append(part["text"])
        return "\n".join(parts)
    return ""


def parse_user_messages(log_text: str) -> list[dict[str, Any]]:
    """Return the real user messages in one session log, in file order."""
    messages: list[dict[str, Any]] = []
    for line in log_text.splitlines():
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if entry.get("type") != "user/message":
            continue
        data = entry.get("data")
        if not isinstance(data, dict):
            continue
        source = data.get("source")
        if not isinstance(source, dict) or source.get("kind") != "user":
            continue
        text = content_text(data.get("content")).strip()
        if not text:
            continue
        messages.append(
            {
                "hash": hashlib.sha1(text.encode("utf-8")).hexdigest(),
                "text": text,
                "ts": entry.get("time"),
            }
        )
    return messages


def iter_user_messages(paths: list[Path]) -> Iterator[dict[str, Any]]:
    for path in paths:
        yield from parse_user_messages(read_log(path))
