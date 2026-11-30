import json
import tempfile
import unittest
from pathlib import Path

from context_engine.config import SourceSpec
from context_engine.ir import Kind
from context_engine.sources import FilesSource, MemorySource, SessionSource, SkillsSource, split_markdown
from context_engine.sources.skills import parse_frontmatter


class SplitMarkdownTest(unittest.TestCase):
    def test_sections(self):
        text = "# top\nintro\n\n## a\nbody a\n\n### b\nbody b"
        sections = split_markdown(text, max_chars=1000)
        self.assertEqual([h for h, _ in sections], ["top", "a", "b"])
        self.assertEqual(sections[1][1], "body a")


class MemorySourceTest(unittest.TestCase):
    def test_headings_and_tags(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "MEMORY.md"
            path.write_text("# m\n\n## 工作方式\n- rust\n\n## 决策\n- one\n", encoding="utf-8")
            spec = SourceSpec(type="memory", path=str(path), scope="personal", priority=0.6)
            chunks = list(MemorySource(spec).scan())
            self.assertEqual(len(chunks), 2)
            self.assertTrue(all(c.kind is Kind.MEMORY for c in chunks))
            self.assertIn("curated", chunks[0].tags)
            self.assertEqual(chunks[0].scope, "personal")
            self.assertTrue(all(c.provenance.path.endswith("MEMORY.md") for c in chunks))


class SkillsSourceTest(unittest.TestCase):
    def test_frontmatter_and_sections(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "skills"
            skill = root / "demo"
            skill.mkdir(parents=True)
            (skill / "SKILL.md").write_text(
                "---\nname: demo-skill\ndescription: does demo things\n---\n\n# Demo\n\n## Rules\n- be nice\n",
                encoding="utf-8",
            )
            chunks = list(SkillsSource(SourceSpec(type="skills", path=str(root))).scan())
            self.assertTrue(chunks)
            card = next(c for c in chunks if c.metadata.get("role") == "index")
            self.assertEqual(card.metadata["skill"], "demo-skill")
            self.assertIn("does demo things", card.content)
            self.assertIn("skill", card.tags)
            body = [c for c in chunks if c.metadata.get("role") == "body"]
            self.assertTrue(body)
            self.assertTrue(all(c.fidelity.value == "exact" for c in body))
            self.assertTrue(all(c.group_id == "skill:demo-skill" for c in body))


class SkillContractTest(unittest.TestCase):
    def test_frontmatter_lists_and_nested_metadata(self):
        text = """---
name: demo
description: does things
allowed-tools:
  - Bash(git:*)
  - Read
metadata:
  owner: team
---
body
"""
        meta, body = parse_frontmatter(text)
        self.assertEqual(meta["name"], "demo")
        self.assertEqual(meta["allowed-tools"], ["Bash(git:*)", "Read"])
        self.assertEqual(meta["metadata"]["owner"], "team")
        self.assertEqual(body.strip(), "body")

    def test_skill_declares_tools_and_resources(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "skills"
            skill = root / "deploy"
            (skill / "scripts").mkdir(parents=True)
            (skill / "scripts" / "run.py").write_text("print(1)\n", encoding="utf-8")
            (skill / "SKILL.md").write_text(
                "---\nname: deploy\ndescription: deploy it\nallowed-tools:\n  - Bash(git:*)\n  - mcp__git__push\n---\n"
                "Run `scripts/run.py` first. See references/missing.md for details.\n",
                encoding="utf-8",
            )
            chunks = list(SkillsSource(SourceSpec(type="skills", path=str(root))).scan())
            card = next(c for c in chunks if c.metadata.get("role") == "index")
            self.assertIn("Bash", card.metadata["required_tools"])
            self.assertIn("mcp__git__push", card.metadata["required_tools"])
            self.assertIn("tools: Bash, mcp__git__push", card.content)
            self.assertIn("scripts/run.py", card.metadata["resources"])
            self.assertTrue(any("references/missing.md" in e for e in card.metadata["validation_errors"]))
            self.assertIn("references/missing.md", card.content)
            self.assertIn("scripts/run.py", card.content)


class SessionSourceTest(unittest.TestCase):
    def test_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "s.jsonl"
            with path.open("w", encoding="utf-8") as fh:
                for i in range(7):
                    fh.write(json.dumps({"role": "user", "content": f"m{i}", "timestamp": 1700000000 + i}) + "\n")
            chunks = list(SessionSource(SourceSpec(type="session", path=str(path), options={"window": 3})).scan())
            self.assertEqual(len(chunks), 3)
            self.assertTrue(all(c.kind is Kind.SESSION for c in chunks))
            self.assertEqual(chunks[0].metadata["turns"], 3)


class FilesSourceTest(unittest.TestCase):
    def test_kind_override_and_skip_venv(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.md").write_text("# A\nhello", encoding="utf-8")
            (root / ".venv").mkdir()
            (root / ".venv" / "x.md").write_text("# X\nnope", encoding="utf-8")
            spec = SourceSpec(type="files", path=str(root), options={"kind": "instruction"})
            chunks = list(FilesSource(spec).scan())
            self.assertEqual(len(chunks), 1)
            self.assertIs(chunks[0].kind, Kind.INSTRUCTION)


if __name__ == "__main__":
    unittest.main()
