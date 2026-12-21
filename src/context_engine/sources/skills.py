"""Skill manuals: SKILL.md per AgentSkills/OpenClaw frontmatter.

A skill is emitted as two artifacts of different fidelity:

1. an **index card** (~50 tokens: name, when-to-use, tools, resources, path),
   marked ``exact`` because it is canonical routing data and must not be
   paraphrased. It stays in the pack when the body cannot fit;
2. the **body**, marked ``fidelity=exact`` and grouped by ``group_id`` so it is
   either included verbatim and complete, or dropped whole with a violation.

A skill is not pure text: it declares tools (``allowed-tools``, ``command-tool``,
``mcp__*`` calls) and resources (``scripts/``, ``references/``, ``assets/``).
Both are extracted into metadata and into the card, so a dropped body still tells
the model what the procedure needs.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Iterable

from ..ir import ContextChunk, Fidelity, Kind, Provenance, SourceClass
from .base import Source, read_text, split_markdown

REQUIRED_FIELDS = ("name", "description")
_RESOURCE = re.compile(r"(?<![\w/])((?:scripts|references|assets|agents)/[A-Za-z0-9_./-]+)")
_MCP_TOOL = re.compile(r"mcp__[A-Za-z0-9_]+(?:__[A-Za-z0-9_]+)*")


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        return value[1:-1]
    return value


def _inline_list(value: str) -> list[str]:
    inner = value.strip()[1:-1]
    return [_unquote(part) for part in inner.split(",") if part.strip()]


def parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Parse the small YAML subset used by SKILL.md.

    Supports scalars, inline lists, block lists and one level of nested maps
    (``metadata:``). It is deliberately not a full YAML parser.
    """
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end == -1:
        return {}, text
    raw = text[3:end]
    data: dict[str, Any] = {}
    key: str | None = None
    for line in raw.splitlines():
        if not line.strip() or line.strip().startswith("#"):
            continue
        if line.startswith((" ", "\t")):
            stripped = line.strip()
            if key is None:
                continue
            if stripped.startswith("- "):
                if not isinstance(data.get(key), list):
                    data[key] = []
                data[key].append(_unquote(stripped[2:].strip()))
            elif ":" in stripped:
                if not isinstance(data.get(key), dict):
                    data[key] = {}
                sub_key, sub_value = stripped.split(":", 1)
                data[key][sub_key.strip()] = _unquote(sub_value.strip())
            continue
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip()
        value = value.strip()
        if not value:
            data[key] = None
        elif value.startswith("[") and value.endswith("]"):
            data[key] = _inline_list(value)
        elif value.startswith("{") and value.endswith("}"):
            try:
                data[key] = json.loads(value)
            except json.JSONDecodeError:
                data[key] = _unquote(value)
        else:
            data[key] = _unquote(value)
    return data, text[end + 4 :].lstrip("\n")


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(v) for v in value if str(v).strip()]
    if isinstance(value, str):
        return [part.strip() for part in value.split(",") if part.strip()]
    return []


def tool_name(spec: str) -> str:
    """``Bash(git:*)`` -> ``Bash``; keeps plain tool names intact."""
    return re.sub(r"\(.*\)$", "", str(spec)).strip()


def extract_contract(meta: dict[str, Any], body: str, skill_file: Path) -> dict[str, Any]:
    tools = {tool_name(t) for t in _as_list(meta.get("allowed-tools")) if tool_name(t)}
    command_tool = meta.get("command-tool")
    if isinstance(command_tool, str) and command_tool.strip():
        tools.add(tool_name(command_tool))
    tools.update(_MCP_TOOL.findall(body))

    referenced = sorted({m.group(1).rstrip(".,;:)") for m in _RESOURCE.finditer(body)})
    missing = [ref for ref in referenced if not (skill_file.parent / ref).exists()]
    errors: list[str] = []
    for field in REQUIRED_FIELDS:
        if not str(meta.get(field) or "").strip():
            errors.append(f"missing required frontmatter field: {field}")
    errors.extend(f"resource not found: {ref}" for ref in missing)
    return {
        "required_tools": sorted(tools),
        "resources": referenced,
        "missing_resources": missing,
        "validation_errors": errors,
    }


class SkillsSource(Source):
    type = "skills"
    source_class = SourceClass.STATIC

    def candidate_files(self) -> list[Path]:
        files: list[Path] = []
        seen: set[Path] = set()
        for root in self.paths():
            if not root.exists():
                continue
            for skill_file in sorted(root.rglob("SKILL.md")):
                resolved = skill_file.resolve()
                if resolved in seen:
                    continue
                seen.add(resolved)
                files.append(resolved)
        return files

    def scan(self, paths: Iterable[Path] | None = None) -> Iterable[ContextChunk]:
        max_chars = int(self.spec.options.get("max_chars", 1600))
        emit_cards = bool(self.spec.options.get("cards", True))
        wanted = {Path(p).resolve() for p in paths} if paths is not None else None
        for skill_file in self.candidate_files():
            if wanted is not None and skill_file not in wanted:
                continue
            if True:
                text = read_text(skill_file)
                if not text.strip():
                    continue
                meta, body = parse_frontmatter(text)
                name = str(meta.get("name") or skill_file.parent.name)
                description = str(meta.get("description") or "")
                contract = extract_contract(meta, body, skill_file)
                try:
                    mtime = skill_file.stat().st_mtime
                except OSError:
                    mtime = None
                group = f"skill:{name}"

                if emit_cards:
                    lines = [f"skill: {name}", f"when: {description or '(no description)'}"]
                    if contract["required_tools"]:
                        lines.append("tools: " + ", ".join(contract["required_tools"]))
                    if contract["resources"]:
                        lines.append("resources: " + ", ".join(contract["resources"]))
                    lines.append(f"load: {skill_file}")
                    yield ContextChunk(
                        kind=Kind.SKILL,
                        title=f"{name} (index)",
                        content="\n".join(lines),
                        scope=self.spec.scope,
                        priority=min(1.0, self.spec.priority + 0.15),
                        tags=["skill", "index", name],
                        fidelity=Fidelity.EXACT,
                        provenance=Provenance(source="skills", path=str(skill_file), locator="index", mtime=mtime),
                        updated_at=mtime,
                        metadata={
                            "skill": name,
                            "role": "index",
                            "description": description,
                            **contract,
                        },
                    )

                intro = f"{description}\n\n" if description else ""
                sections = split_markdown(body, max_chars=max_chars) or [("", body)]
                for index, (heading, section) in enumerate(sections):
                    title = f"{name} / {heading}" if heading else name
                    content = (intro + section) if index == 0 and intro else section
                    yield ContextChunk(
                        kind=Kind.SKILL,
                        title=title,
                        content=content,
                        scope=self.spec.scope,
                        priority=self.spec.priority,
                        tags=["skill", name],
                        fidelity=Fidelity.EXACT,
                        group_id=group,
                        provenance=Provenance(
                            source="skills",
                            path=str(skill_file),
                            locator=heading or None,
                            mtime=mtime,
                        ),
                        updated_at=mtime,
                        metadata={
                            "skill": name,
                            "role": "body",
                            "part": index + 1,
                            "parts": len(sections),
                            "description": description,
                            **contract,
                        },
                    )
