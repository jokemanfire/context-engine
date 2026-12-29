"""Configuration for style self-evolution: learn how the user talks."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


def _esc(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


@dataclass
class StyleEvolutionConfig:
    """Style self-evolution: learn how the user talks and sync it to AGENTS.md."""

    enabled: bool = False
    mode: str = "auto"  # heuristic | llm | auto
    session_root: str = ""
    out_dir: str = ""
    agents_file: str = ""
    budget_tokens: int = 450
    min_messages: int = 40
    min_new_messages: int = 8
    window_messages: int = 600
    max_examples: int = 4
    max_rules: int = 2
    interval_seconds: float = 1800.0
    base_url: str = "https://api.deepseek.com"
    model_name: str = "deepseek-chat"
    api_key_env: str = "DEEPSEEK_API_KEY"
    timeout: float = 60.0

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "StyleEvolutionConfig":
        cfg = cls()
        if "enabled" in data:
            cfg.enabled = bool(data["enabled"])
        for key in ("mode", "session_root", "out_dir", "agents_file", "base_url", "model_name", "api_key_env"):
            if key in data:
                setattr(cfg, key, str(data[key]))
        for key in ("budget_tokens", "min_messages", "min_new_messages", "window_messages", "max_examples", "max_rules"):
            if key in data:
                setattr(cfg, key, int(data[key]))
        for key in ("interval_seconds", "timeout"):
            if key in data:
                setattr(cfg, key, float(data[key]))
        return cfg

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "mode": self.mode,
            "session_root": self.session_root,
            "out_dir": self.out_dir,
            "agents_file": self.agents_file,
            "budget_tokens": self.budget_tokens,
            "min_messages": self.min_messages,
            "min_new_messages": self.min_new_messages,
            "window_messages": self.window_messages,
            "max_examples": self.max_examples,
            "max_rules": self.max_rules,
            "interval_seconds": self.interval_seconds,
            "base_url": self.base_url,
            "model_name": self.model_name,
            "api_key_env": self.api_key_env,
            "timeout": self.timeout,
        }

    def to_toml(self) -> str:
        lines = [
            "[style_evolution]",
            f"enabled = {'true' if self.enabled else 'false'}",
            f'mode = "{_esc(self.mode)}"',
            f'session_root = "{_esc(self.session_root)}"',
            f'out_dir = "{_esc(self.out_dir)}"',
            f'agents_file = "{_esc(self.agents_file)}"',
            f"budget_tokens = {int(self.budget_tokens)}",
            f"min_messages = {int(self.min_messages)}",
            f"min_new_messages = {int(self.min_new_messages)}",
            f"window_messages = {int(self.window_messages)}",
            f"max_examples = {int(self.max_examples)}",
            f"max_rules = {int(self.max_rules)}",
            f"interval_seconds = {float(self.interval_seconds):.1f}",
            f'base_url = "{_esc(self.base_url)}"',
            f'model_name = "{_esc(self.model_name)}"',
            f'api_key_env = "{_esc(self.api_key_env)}"',
            f"timeout = {float(self.timeout):.1f}",
        ]
        return "\n".join(lines) + "\n"
