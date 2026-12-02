import json
import tempfile
import unittest
from pathlib import Path

from context_engine.config import Config, SourceSpec, dsh_preset, load_config
from context_engine.ir import Kind
from context_engine.sources import DshSessionSource


def write_dsh_log(root: Path, name: str = "session.v3.jsonl") -> Path:
    path = root / name
    path.write_text(
        "\n".join(
            json.dumps(entry, ensure_ascii=False)
            for entry in [
                {"version": 3, "id": "s1", "cwd": "/work", "createdAt": 1},
                {"type": "turn/start", "seq": 0, "time": 1, "data": {"turn": 1}},
                {
                    "type": "user/message",
                    "seq": 1,
                    "time": 2,
                    "data": {
                        "id": "m1",
                        "role": "user",
                        "content": [{"type": "text", "text": "部署失败怎么排查"}],
                    },
                },
                {
                    "type": "assistant/message",
                    "seq": 2,
                    "time": 3,
                    "data": {
                        "id": "m2",
                        "role": "assistant",
                        "content": [{"type": "text", "text": "先看日志再回滚"}],
                    },
                },
                {"type": "turn/end", "seq": 3, "time": 4, "data": {"turn": 1}},
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    return path


class DshSessionSourceTest(unittest.TestCase):
    def test_reads_only_message_events(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = write_dsh_log(root)
            spec = SourceSpec(type="dsh_session", path=str(root), scope="personal", priority=0.45, options={"window": 6})
            chunks = list(DshSessionSource(spec).scan())
            self.assertEqual(len(chunks), 1)
            chunk = chunks[0]
            self.assertIs(chunk.kind, Kind.SESSION)
            self.assertIn("user: 部署失败怎么排查", chunk.content)
            self.assertIn("assistant: 先看日志再回滚", chunk.content)
            self.assertEqual(chunk.metadata["turns"], 2)
            self.assertEqual(chunk.provenance.path, str(path.resolve()))
            self.assertEqual(chunk.created_at, 2.0)
            self.assertEqual(chunk.updated_at, 3.0)

    def test_windows_long_sessions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "long.jsonl"
            lines = [json.dumps({"version": 3, "id": "long"})]
            for index in range(6):
                lines.append(
                    json.dumps(
                        {
                            "type": "user/message",
                            "seq": index,
                            "time": index,
                            "data": {
                                "role": "user",
                                "content": [{"type": "text", "text": f"turn {index} " + "x" * 40}],
                            },
                        }
                    )
                )
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            spec = SourceSpec(type="dsh_session", path=str(root), options={"window": 2, "max_chars": 100})
            chunks = list(DshSessionSource(spec).scan())
            self.assertGreaterEqual(len(chunks), 3)
            self.assertTrue(all(c.metadata["turns"] <= 2 for c in chunks))

    def test_ignores_compressed_and_unrelated_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_dsh_log(root)
            (root / "session.v3.jsonl.zstd").write_bytes(b"\x28\xb5\x2f\xfd")
            (root / "notes.md").write_text("not a session", encoding="utf-8")
            spec = SourceSpec(type="dsh_session", path=str(root))
            source = DshSessionSource(spec)
            self.assertEqual([p.name for p in source.candidate_files()], ["session.v3.jsonl"])


class DshPresetTest(unittest.TestCase):
    def test_preset_points_at_workspace_and_deployment(self):
        config = dsh_preset("/tmp/dsh-deployment", "/tmp/dsh-workspace")
        self.assertEqual(config.name, "dsh-deployment")
        types = [source.type for source in config.sources]
        self.assertEqual(types, ["files", "files", "dsh_session"])
        self.assertEqual(
            config.sources[0].paths(),
            ["/tmp/dsh-workspace/AGENTS.md", "/tmp/dsh-workspace/CLAUDE.md"],
        )
        self.assertEqual(config.sources[2].paths(), ["/tmp/dsh-deployment/sessions"])


class ConfigRoundTripTest(unittest.TestCase):
    def test_source_options_survive_serialization(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Config(
                name="round-trip",
                sources=[
                    SourceSpec(
                        type="dsh_session",
                        path=str(Path(tmp) / "sessions"),
                        priority=0.45,
                        options={"window": 3, "tags": ["dsh"]},
                    )
                ],
            )
            path = Path(tmp) / "context-engine.toml"
            path.write_text(config.to_toml(), encoding="utf-8")
            loaded = load_config(path)
            self.assertEqual(loaded.sources[0].options, {"window": 3, "tags": ["dsh"]})


if __name__ == "__main__":
    unittest.main()
