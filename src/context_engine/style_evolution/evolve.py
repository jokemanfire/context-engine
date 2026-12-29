"""The evolution loop: learn from real user turns, gate, version, roll back.

The loop is intentionally boring: collect the user's own messages from DSH
session logs, build a style profile, validate it against the corpus (quotes must
be verbatim, budget respected, nothing learned from injected prompts), then
write it to ``profile.json`` / ``profile.md`` and mirror it into a managed block
of ``AGENTS.md`` (the file DSH loads into every session). Every accepted version
is kept under ``history/`` so a bad profile can be rolled back with one command.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from ..compressors import CompressSpec
from .config import StyleEvolutionConfig
from ..tokenizer import count_tokens
from . import sessions, style

BLOCK_START = "<!-- context-engine:evolution:start"
BLOCK_END = "<!-- context-engine:evolution:end -->"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp.{os.getpid()}")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


_SUBSTANTIVE_KEYS = (
    "summary",
    "habits",
    "rules",
    "vocabulary",
    "openers",
    "particles",
    "examples",
    "mode",
)


def _substantive(profile: dict[str, Any]) -> dict[str, Any]:
    """Content that defines the profile; version/timestamps/stats are noise here."""
    return {key: profile.get(key) for key in _SUBSTANTIVE_KEYS}


def clean_texts(cfg: StyleEvolutionConfig) -> list[str]:
    """Real, clean user messages from the configured session root, deduped."""
    if not cfg.session_root:
        return []
    root = Path(cfg.session_root).expanduser()
    texts: list[str] = []
    seen: set[str] = set()
    for path in sessions.candidate_files(root):
        for message in sessions.parse_user_messages(sessions.read_log(path)):
            text = message["text"]
            if message["hash"] in seen or not sessions.is_style_sample(text):
                continue
            seen.add(message["hash"])
            texts.append(text)
    return texts[-cfg.window_messages :]


def sync_agents_file(path: str | Path, rendered: str, version: int) -> bool:
    """Write the profile into a managed block of an existing/other markdown file."""
    p = Path(path).expanduser()
    block = f"{BLOCK_START} v{version} -->\n{rendered.rstrip()}\n{BLOCK_END}"
    existing = p.read_text(encoding="utf-8") if p.exists() else ""
    if BLOCK_START in existing and BLOCK_END in existing:
        pre = existing[: existing.index(BLOCK_START)]
        post = existing[existing.index(BLOCK_END) + len(BLOCK_END) :]
        updated = pre + block + post
        if not updated.endswith("\n"):
            updated += "\n"
    else:
        updated = existing.rstrip()
        updated = (updated + "\n\n" if updated else "") + block + "\n"
    if updated == existing:
        return False
    if p.exists():
        mode = p.stat().st_mode & 0o777
        _atomic_write(p, updated)
        try:
            p.chmod(mode)
        except OSError:
            pass
    else:
        _atomic_write(p, updated)
    return True


class Evolver:
    def __init__(self, cfg: StyleEvolutionConfig, *, log: Callable[[str], None] | None = None):
        self.cfg = cfg
        self.out_dir = Path(cfg.out_dir).expanduser() if cfg.out_dir else Path.cwd() / ".ctxe" / "evolution"
        self._log = log or (lambda _msg: None)

    # -- paths ------------------------------------------------------------
    @property
    def state_path(self) -> Path:
        return self.out_dir / "state.json"

    @property
    def profile_path(self) -> Path:
        return self.out_dir / "profile.json"

    @property
    def markdown_path(self) -> Path:
        return self.out_dir / "profile.md"

    def _history_path(self, version: int) -> Path:
        return self.out_dir / "history" / f"v{version}.json"

    def _history(self) -> list[int]:
        folder = self.out_dir / "history"
        if not folder.is_dir():
            return []
        versions = []
        for p in folder.glob("v*.json"):
            stem = p.stem[1:]
            if stem.isdigit():
                versions.append(int(stem))
        return sorted(versions)

    # -- status / rollback --------------------------------------------------
    def status(self) -> dict[str, Any]:
        state = _read_json(self.state_path)
        profile = _read_json(self.profile_path)
        return {
            "enabled": self.cfg.enabled,
            "mode": self.cfg.mode,
            "out_dir": str(self.out_dir),
            "version": profile.get("version", 0),
            "samples": profile.get("samples", 0),
            "generated_at": profile.get("generated_at"),
            "profile_mode": profile.get("mode"),
            "last_status": state.get("status"),
            "last_error": state.get("error"),
            "last_run": state.get("last_run"),
            "agents_file": self.cfg.agents_file or None,
            "history": self._history(),
            "profile_path": str(self.markdown_path),
        }

    def rollback(self, version: int) -> dict[str, Any]:
        source = self._history_path(version)
        if not source.exists():
            return {"status": "error", "error": f"no history for version {version}"}
        profile = _read_json(source)
        rendered = style.render_markdown(profile)
        _atomic_write(self.profile_path, json.dumps(profile, ensure_ascii=False, indent=2))
        _atomic_write(self.markdown_path, rendered)
        synced = False
        if self.cfg.agents_file:
            synced = sync_agents_file(self.cfg.agents_file, rendered, int(profile.get("version", version)))
        state = _read_json(self.state_path)
        state.update(
            status="rolled_back",
            version=int(profile.get("version", version)),
            last_run=time.time(),
            last_rollback=_now(),
        )
        _atomic_write(self.state_path, json.dumps(state, ensure_ascii=False, indent=2))
        return {"status": "rolled_back", "version": profile.get("version", version), "synced": synced, "profile": rendered}

    # -- one step -----------------------------------------------------------
    def _spec(self) -> CompressSpec:
        return CompressSpec(
            model="llm",
            base_url=self.cfg.base_url,
            model_name=self.cfg.model_name,
            api_key_env=self.cfg.api_key_env,
            timeout=self.cfg.timeout,
        )

    def _propose(self, texts: list[str], version: int) -> dict[str, Any]:
        profile = style.heuristic_profile(texts, max_examples=self.cfg.max_examples, max_rules=self.cfg.max_rules)
        profile["version"] = version
        profile["generated_at"] = _now()
        profile["samples"] = len(texts)
        profile["mode"] = "heuristic"
        want_llm = self.cfg.mode == "llm" or (
            self.cfg.mode == "auto" and bool(os.environ.get(self.cfg.api_key_env))
        )
        if want_llm:
            try:
                profile = style.llm_refine_profile(profile, texts, self._spec())
                profile["llm_error"] = None
            except Exception as exc:  # LLM is optional; the heuristic floor stays
                profile["llm_error"] = str(exc)[:200]
        return style.fit_profile(profile, self.cfg.budget_tokens)

    def run_once(self, *, force: bool = False) -> dict[str, Any]:
        if not self.cfg.enabled:
            return {"status": "disabled"}
        if not self.cfg.session_root:
            return {"status": "error", "error": "style_evolution.session_root is not configured"}
        self.out_dir.mkdir(parents=True, exist_ok=True)
        lock_path = self.out_dir / ".lock"
        with lock_path.open("w") as lock:
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return {"status": "locked"}
            return self._run_locked(force=force)

    def _run_locked(self, *, force: bool) -> dict[str, Any]:
        state = _read_json(self.state_path)
        now = time.time()
        last_run = state.get("last_run") or 0.0
        if not force and last_run and now - float(last_run) < self.cfg.interval_seconds:
            return {"status": "skipped", "reason": "interval", "next_in": self.cfg.interval_seconds - (now - float(last_run))}

        texts = clean_texts(self.cfg)
        if len(texts) < max(1, self.cfg.min_messages):
            return {"status": "skipped", "reason": "not_enough_samples", "samples": len(texts)}

        current = _read_json(self.profile_path)
        current_version = int(current.get("version", 0))
        if (
            not force
            and current_version > 0
            and len(texts) - int(state.get("last_message_count", 0)) < self.cfg.min_new_messages
        ):
            return {"status": "skipped", "reason": "no_new_messages", "samples": len(texts)}

        candidate = self._propose(texts, current_version + 1)
        errors = style.validate_profile(candidate, texts, self.cfg.budget_tokens)
        if len(texts) < self.cfg.min_messages:
            errors.append(f"only {len(texts)} style samples (need {self.cfg.min_messages})")
        rendered = style.render_markdown(candidate)

        if current and _substantive(candidate) == _substantive(current):
            current_md = style.render_markdown(current)
            synced = False
            sync_error = None
            if self.cfg.agents_file:
                try:
                    synced = sync_agents_file(self.cfg.agents_file, current_md, current_version)
                except OSError as exc:
                    sync_error = str(exc)[:200]
            state.update(
                status="unchanged",
                last_run=now,
                last_message_count=len(texts),
                last_attempt=_now(),
                error=sync_error,
            )
            _atomic_write(self.state_path, json.dumps(state, ensure_ascii=False, indent=2))
            return {
                "status": "unchanged",
                "version": current_version,
                "samples": len(texts),
                "synced": synced,
                "error": sync_error,
                "profile": current_md,
            }

        if errors:
            _atomic_write(
                self.out_dir / "rejected.json",
                json.dumps({"ts": _now(), "errors": errors, "candidate": candidate}, ensure_ascii=False, indent=2),
            )
            state.update(status="rejected", last_run=now, last_attempt=_now(), error="; ".join(errors))
            _atomic_write(self.state_path, json.dumps(state, ensure_ascii=False, indent=2))
            return {"status": "rejected", "errors": errors}

        version = candidate["version"]
        _atomic_write(self._history_path(version), json.dumps(candidate, ensure_ascii=False, indent=2))
        _atomic_write(self.profile_path, json.dumps(candidate, ensure_ascii=False, indent=2))
        _atomic_write(self.markdown_path, rendered)
        synced = False
        sync_error = None
        if self.cfg.agents_file:
            try:
                synced = sync_agents_file(self.cfg.agents_file, rendered, version)
            except OSError as exc:
                sync_error = str(exc)[:200]
        state.update(
            status="updated",
            version=version,
            last_run=now,
            last_attempt=_now(),
            last_message_count=len(texts),
            last_profile_hash=hashlib.sha1(rendered.encode("utf-8")).hexdigest(),
            error=sync_error,
        )
        _atomic_write(self.state_path, json.dumps(state, ensure_ascii=False, indent=2))
        self._log(f"style profile v{version} updated from {len(texts)} samples (agents synced={synced})")
        return {
            "status": "updated",
            "version": version,
            "samples": len(texts),
            "tokens": count_tokens(rendered),
            "mode": candidate.get("mode"),
            "llm_error": candidate.get("llm_error"),
            "synced": synced,
            "error": sync_error,
            "profile": rendered,
        }

    # -- background worker ----------------------------------------------------
    def run_forever(self, tick_seconds: float = 60.0) -> None:
        while True:
            try:
                result = self.run_once()
                if result.get("status") not in ("skipped", "disabled", "locked"):
                    self._log(f"evolution: {result.get('status')} v{result.get('version')}")
            except Exception as exc:  # never kill the host process
                self._log(f"evolution error: {exc}")
            time.sleep(max(5.0, min(tick_seconds, max(5.0, self.cfg.interval_seconds))))


def start_worker(
    cfg: StyleEvolutionConfig,
    *,
    tick_seconds: float = 60.0,
    log: Callable[[str], None] | None = None,
) -> threading.Thread | None:
    if not cfg.enabled or not cfg.session_root:
        return None
    evolver = Evolver(cfg, log=log)
    thread = threading.Thread(
        target=evolver.run_forever,
        args=(tick_seconds,),
        daemon=True,
        name="ctxe-evolution",
    )
    thread.start()
    return thread
