"""Model-backed compression: let a real model do the summarizing.

The extractive baseline (:class:`~.compress.HeuristicStudent`) is what the
repository ships, and it is honest about its ceiling: on a dense document it
keeps ~28% of the facts. Compression *quality* is a model problem, so this
module makes "which model" a configuration choice instead of a rewrite:

* :class:`LlmStudent` — any OpenAI-compatible ``/chat/completions`` endpoint.
* :class:`CommandStudent` — any local command that reads the pack on stdin and
  writes the compressed pack on stdout (a distilled checkpoint, a shell script,
  another vendor's CLI).

Both are wrapped by :class:`GuardedCompressor`, which enforces the contract the
fidelity flags promise: ``!exact`` sections and fenced code blocks survive
byte-for-byte, and the result respects the token budget. A model that ignores
the prompt therefore fails loudly (or falls back), it never silently ships half
a skill.
"""

from __future__ import annotations

import json
import os
import subprocess
import urllib.error
import urllib.request
from typing import Callable, Protocol, runtime_checkable

from ..errors import ProtectionError
from ..tokenizer import count_tokens
from .integrity import verify_preservation

_SYSTEM = (
    "You compress a context pack for a coding agent.\n"
    "Hard rules, in order:\n"
    "1. Reproduce every line that starts with '--- [' unchanged.\n"
    "2. Reproduce every fenced code block (lines starting with ```) byte-for-byte.\n"
    "3. Any section whose header ends with '!exact' must be reproduced verbatim and\n"
    "   complete: no paraphrase, no truncation, no reordering.\n"
    "4. For the rest, drop redundancy and keep facts, numbers, identifiers, file\n"
    "   paths, versions and decisions. Prefer short lines over prose.\n"
    "5. Output only the compressed pack. No preamble, no commentary, no fences you\n"
    "   did not receive.\n"
    "6. Stay within the token budget you are given."
)


@runtime_checkable
class RawCompressor(Protocol):
    """A compressor that does not yet enforce the fidelity contract."""

    name: str

    def compress(self, text: str, max_tokens: int) -> str:  # pragma: no cover - protocol
        ...


class LlmStudent:
    """OpenAI-compatible chat completion as the compressor.

    Dependency-free (``urllib``): the engine's only real dependency stays the
    standard library. ``api_key_env`` names the environment variable to read —
    the key itself never enters the config file.
    """

    name = "llm"

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key_env: str = "DEEPSEEK_API_KEY",
        timeout: float = 60.0,
        temperature: float = 0.0,
        complete: Callable[[str, str, int], str] | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key_env = api_key_env
        self.timeout = timeout
        self.temperature = temperature
        # Injected in tests: (system, user, max_tokens) -> assistant text.
        self._complete = complete or self._post

    # -- transport -------------------------------------------------------
    def _post(self, system: str, user: str, max_tokens: int) -> str:
        key = os.environ.get(self.api_key_env, "")
        if not key:
            raise ProtectionError(
                f"compressor 'llm' needs ${self.api_key_env} (or fallback = 'heuristic')"
            )
        payload = {
            "model": self.model or "deepseek-chat",
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": self.temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "content-type": "application/json",
                "authorization": f"Bearer {key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                body = json.loads(response.read().decode("utf-8", "replace"))
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise ProtectionError(f"llm compressor call failed: {exc}") from exc
        choices = body.get("choices") or []
        if not choices:
            raise ProtectionError("llm compressor returned no choices")
        content = (choices[0].get("message") or {}).get("content") or ""
        if not content.strip():
            raise ProtectionError("llm compressor returned empty content")
        return content.strip()

    # -- interface -------------------------------------------------------
    def compress(self, text: str, max_tokens: int) -> str:
        user = f"Token budget: {max_tokens}.\n\n<context-pack>\n{text}\n</context-pack>"
        return self._complete(_SYSTEM, user, max_tokens)


class CommandStudent:
    """Any local command: pack on stdin, compressed pack on stdout."""

    name = "command"

    def __init__(self, command: list[str], timeout: float = 120.0) -> None:
        if not command:
            raise ProtectionError("compressor 'command' needs a non-empty command list")
        self.command = list(command)
        self.timeout = timeout

    def compress(self, text: str, max_tokens: int) -> str:
        env = {**os.environ, "CTXE_MAX_TOKENS": str(max_tokens)}
        try:
            proc = subprocess.run(
                self.command,
                input=text.encode("utf-8"),
                capture_output=True,
                timeout=self.timeout,
                env=env,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise ProtectionError(f"command compressor failed: {exc}") from exc
        if proc.returncode != 0:
            detail = proc.stderr.decode("utf-8", "replace").strip()[:200]
            raise ProtectionError(f"command compressor exited {proc.returncode}: {detail}")
        out = proc.stdout.decode("utf-8", "replace").strip()
        if not out:
            raise ProtectionError("command compressor produced no output")
        return out


class GuardedCompressor:
    """Wrap a raw compressor with the fidelity + budget contract.

    ``fallback`` runs when the model output would break the contract (dropped an
    ``!exact`` section or a code fence); with no fallback the violation raises
    :class:`ProtectionError` instead of shipping a lossy pack.
    """

    name = "guarded"

    def __init__(
        self,
        inner: RawCompressor,
        fallback: RawCompressor | None = None,
        allow_overflow: bool = False,
    ) -> None:
        self.inner = inner
        self.fallback = fallback
        self.allow_overflow = allow_overflow
        self.name = getattr(inner, "name", "guarded")
        # "inner" or "fallback" after the last call, so callers can report
        # honestly whether the model actually produced the output.
        self.last = ""

    def compress(self, text: str, max_tokens: int) -> str:
        try:
            compressed = self.inner.compress(text, max_tokens)
        except ProtectionError:
            if self.fallback is None:
                raise
            self.last = "fallback"
            return self.fallback.compress(text, max_tokens)

        report = verify_preservation(text, compressed)
        if not report["ok"]:
            if self.fallback is not None:
                self.last = "fallback"
                return self.fallback.compress(text, max_tokens)
            raise ProtectionError(
                "compressor dropped protected content "
                f"({report['missing_blocks']} exact section(s), "
                f"{report['missing_fences']} code fence(s)); "
                f"examples: {report['missing_examples']}"
            )
        self.last = "inner"
        size = count_tokens(compressed)
        if size > max_tokens and not self.allow_overflow:
            raise ProtectionError(
                f"compressor returned {size} tokens for a budget of {max_tokens}"
            )
        return compressed
