"""DeepSeek Harness session logs as context chunks.

Each DSH session is an append-only JSONL file: one header line, then typed
events (`turn/start`, `user/message`, `assistant/message`, `turn/end`, ...).
Only message events carry model-visible text, so this source ignores the rest
and reuses the windowing of the generic session source.
"""

from __future__ import annotations

from typing import Any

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
