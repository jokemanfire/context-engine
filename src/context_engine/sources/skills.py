"""Skill manuals: directories containing SKILL.md with YAML-ish frontmatter.

A skill is emitted as two artifacts of different fidelity:

1. an **index card** (~40 tokens: name, when-to-use, path) that is cheap enough
   to keep in any pack, so the model always knows the skill exists;
2. the **body**, marked ``fidelity=exact`` and grouped by ``group_id`` so it is
   either included verbatim and complete, or dropped whole with a violation.
   Assembly and compression may never paraphrase a procedure.
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterable

from ..ir import ContextChunk, Fidelity, Kind, Provenance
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
        emit_cards = bool(self.spec.options.get("cards", True))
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
                group = f"skill:{name}"

                if emit_cards:
                    card = (
                        f"skill: {name}\n"
                        f"when: {description or '(no description)'}\n"
                        f"load: {skill_file}"
                    )
                    yield ContextChunk(
                        kind=Kind.SKILL,
                        title=f"{name} (index)",
                        content=card,
                        scope=self.spec.scope,
                        priority=min(1.0, self.spec.priority + 0.15),
                        tags=["skill", "index", name],
                        fidelity=Fidelity.STRUCTURED,
                        provenance=Provenance(source="skills", path=str(skill_file), locator="index", mtime=mtime),
                        updated_at=mtime,
                        metadata={"skill": name, "role": "index", "description": description},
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
                        },
                    )
