"""Skill manuals: directories containing SKILL.md with YAML-ish frontmatter."""

from __future__ import annotations

from pathlib import Path
from typing import Iterable

from ..ir import ContextChunk, Kind, Provenance
from .base import Source, read_text, split_markdown


def parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            data: dict[str, str] = {}
            for line in text[3:end].splitlines():
                if ":" in line and not line.startswith((" ", "\t")):
                    key, value = line.split(":", 1)
                    data[key.strip()] = value.strip().strip("'\"")
            return data, text[end + 4 :].lstrip("\n")
    return {}, text


class SkillsSource(Source):
    type = "skills"

    def scan(self) -> Iterable[ContextChunk]:
        max_chars = int(self.spec.options.get("max_chars", 1600))
        seen: set[Path] = set()
        for root in self.paths():
            if not root.exists():
                continue
            for skill_file in sorted(root.rglob("SKILL.md")):
                if skill_file in seen:
                    continue
                seen.add(skill_file)
                text = read_text(skill_file)
                if not text.strip():
                    continue
                meta, body = parse_frontmatter(text)
                name = meta.get("name") or skill_file.parent.name
                description = meta.get("description", "")
                try:
                    mtime = skill_file.stat().st_mtime
                except OSError:
                    mtime = None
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
                        provenance=Provenance(
                            source="skills",
                            path=str(skill_file),
                            locator=heading or None,
                            mtime=mtime,
                        ),
                        updated_at=mtime,
                        metadata={"skill": name, "description": description},
                    )
