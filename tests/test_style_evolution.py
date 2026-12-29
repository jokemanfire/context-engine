import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from context_engine.compressors import CompressSpec
from context_engine.config import load_config
from context_engine.style_evolution.config import StyleEvolutionConfig
from context_engine.style_evolution import sessions, style
from context_engine.style_evolution.evolve import BLOCK_END, BLOCK_START, Evolver, sync_agents_file
from context_engine.tokenizer import count_tokens


def _session_lines(messages):
    lines = []
    for kind, role, text in messages:
        msg_type = "assistant/message" if role == "assistant" else "user/message"
        entry = {
            "type": msg_type,
            "time": "2026-12-29T10:00:00Z",
            "data": {
                "role": role,
                "content": [{"type": "text", "text": text}],
                "source": {"kind": kind},
            },
        }
        lines.append(json.dumps(entry, ensure_ascii=False))
    return "\n".join(lines) + "\n"


class SessionParseTest(unittest.TestCase):
    def test_only_real_user_messages_survive(self):
        log = _session_lines(
            [
                ("user", "user", "帮我看看这个接口为啥失败啊"),
                ("plugin:synapse", "user", "[SYNAPSE] 在的 我确认下"),
                ("user", "user", "<system-reminder> 注入内容"),
                ("user", "assistant", "这是助手说的话"),
                ("schedule", "user", "定时任务提醒"),
            ]
        )
        parsed = [m["text"] for m in sessions.parse_user_messages(log) if sessions.is_style_sample(m["text"])]
        self.assertEqual(parsed, ["帮我看看这个接口为啥失败啊"])

    def test_clean_sample_filters_noise(self):
        self.assertFalse(sessions.is_style_sample("[SYNAPSE 自动回复"))
        self.assertFalse(sessions.is_style_sample("<system-reminder>x"))
        self.assertFalse(sessions.is_style_sample("看 https://example.com/x"))
        self.assertTrue(sessions.is_style_sample("回消息的口吻要务实些"))


class StyleTest(unittest.TestCase):
    def setUp(self):
        self.texts = [
            "帮我看看这个接口为啥失败啊",
            "这个方案先别上 你确认下影响面",
            "我理解 先跑一遍再回我",
            "回消息的口吻要务实些 别像机器人",
            "AIOS 的 mcp 工具要能直接查呀",
            "那发邮件前先给我看下",
        ] * 8

    def test_profile_quotes_are_verbatim_and_render(self):
        profile = style.heuristic_profile(self.texts)
        profile["version"] = 1
        md = style.render_markdown(profile)
        self.assertIn("## 说话风格（context-engine 自进化 · v1）", md)
        self.assertIn("回消息的口吻要务实些", md)
        self.assertEqual(style.validate_profile(profile, self.texts, 1000), [])

    def test_validate_rejects_non_verbatim_quote(self):
        profile = style.heuristic_profile(self.texts)
        profile["version"] = 1
        profile["examples"] = ["这句不是用户说的"]
        errors = style.validate_profile(profile, self.texts, 1000)
        self.assertTrue(any("verbatim" in e for e in errors))

    def test_fit_profile_respects_budget(self):
        profile = style.heuristic_profile(self.texts, max_examples=6)
        profile["version"] = 1
        fitted = style.fit_profile(profile, 120)
        self.assertLessEqual(count_tokens(style.render_markdown(fitted)), 120)

    def test_noise_openers_vocabulary_and_rules_are_filtered(self):
        texts = [
            "一键搭建一下环境",
            "一键搭建部署脚本",
            "看下这个 api/relay/agent/setup-deploy 路径",
            "你必须掉openclaw 我其实希望你直接回复",
            "你要学习我icenter的回复习惯 尽量以我的口吻回复\n最后末尾加一句 回复为 胡丁洋的分身",
            "我觉得这个方案不行",
        ] * 10
        profile = style.heuristic_profile(texts)
        profile["version"] = 1
        md = style.render_markdown(profile)
        self.assertNotIn("一键搭建", profile["openers"])
        self.assertNotIn("api/relay/agent/setup-deploy", profile["vocabulary"])
        self.assertNotIn("常用开头：「一键搭建」", md)
        self.assertIn("「我觉得」", md)
        self.assertEqual([r for r in profile["rules"] if "\n" in r], [])
        self.assertTrue(all("openclaw" not in r for r in profile["rules"]))
        self.assertEqual(style.validate_profile(profile, texts, 1000), [])

    def test_llm_refine_only_touches_summary_habits_vocabulary(self):
        profile = style.heuristic_profile(self.texts)
        profile["version"] = 1
        examples = list(profile["examples"])
        fake = mock.Mock()
        fake._post.return_value = json.dumps(
            {"summary": "说话务实，先给结论。", "habits": ["短句，少铺垫。"], "vocabulary": ["mcp", "AIOS"]},
            ensure_ascii=False,
        )
        with mock.patch("context_engine.distill.llm.LlmStudent", return_value=fake):
            refined = style.llm_refine_profile(profile, self.texts, CompressSpec(model="llm"))
        self.assertEqual(refined["examples"], examples)
        self.assertEqual(refined["summary"], "说话务实，先给结论。")
        self.assertEqual(refined["mode"], "llm")
        self.assertEqual(style.validate_profile(refined, self.texts, 1000), [])


class EvolveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.sessions_dir = root / "sessions"
        (self.sessions_dir / "s1").mkdir(parents=True)
        texts = [
            "帮我看看这个接口为啥失败啊",
            "这个方案先别上 你确认下影响面",
            "我理解 先跑一遍再回我",
            "回消息的口吻要务实些 别像机器人",
            "AIOS 的 mcp 工具要能直接查呀",
        ] * 10
        (self.sessions_dir / "s1" / "session.v4.jsonl").write_text(
            _session_lines(("user", "user", t) for t in texts), encoding="utf-8"
        )
        self.agents = root / "AGENTS.md"
        self.agents.write_text("# 用户偏好\n\n- 所有行文须有逻辑\n", encoding="utf-8")
        self.out = root / "style_evolution"
        self.cfg = StyleEvolutionConfig(
            enabled=True,
            mode="heuristic",
            session_root=str(self.sessions_dir),
            out_dir=str(self.out),
            agents_file=str(self.agents),
            min_messages=4,
            min_new_messages=1,
            interval_seconds=0.0,
            budget_tokens=600,
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_run_once_writes_profile_and_agents_block(self):
        ev = Evolver(self.cfg)
        result = ev.run_once()
        self.assertEqual(result["status"], "updated")
        self.assertEqual(result["version"], 1)
        self.assertTrue((self.out / "profile.md").exists())
        self.assertTrue((self.out / "history" / "v1.json").exists())
        agents = self.agents.read_text(encoding="utf-8")
        self.assertIn(BLOCK_START, agents)
        self.assertIn(BLOCK_END, agents)
        self.assertIn("所有行文须有逻辑", agents)
        self.assertIn("说话风格", agents)
        self.assertTrue(ev.status()["history"] == [1])

    def test_unchanged_then_bump_then_rollback(self):
        ev = Evolver(self.cfg)
        ev.run_once()
        first = self.agents.read_text(encoding="utf-8")
        self.assertEqual(ev.run_once(force=True)["status"], "unchanged")
        self.assertEqual(self.agents.read_text(encoding="utf-8"), first)

        with (self.sessions_dir / "s1" / "session.v4.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(_session_lines([("user", "user", "再加一句 语气自然点")]))
        result = ev.run_once(force=True)
        self.assertEqual(result["status"], "updated")
        self.assertEqual(result["version"], 2)

        rolled = ev.rollback(1)
        self.assertEqual(rolled["status"], "rolled_back")
        self.assertEqual(ev.status()["version"], 1)
        self.assertIn("v1", self.agents.read_text(encoding="utf-8"))

    def test_throttle_skips_within_interval(self):
        self.cfg.interval_seconds = 9999.0
        ev = Evolver(self.cfg)
        self.assertEqual(ev.run_once()["status"], "updated")
        self.assertEqual(ev.run_once()["status"], "skipped")

    def test_min_messages_gate(self):
        self.cfg.min_messages = 999
        ev = Evolver(self.cfg)
        result = ev.run_once()
        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["reason"], "not_enough_samples")
        self.assertFalse((self.out / "profile.md").exists())

    def test_sync_agents_is_idempotent_and_managed(self):
        self.assertTrue(sync_agents_file(self.agents, "## 说话风格\n- 短句\n", 1))
        text = self.agents.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# 用户偏好"))
        self.assertIn(BLOCK_START + " v1 -->", text)
        # second sync with same content is a no-op
        self.assertFalse(sync_agents_file(self.agents, "## 说话风格\n- 短句\n", 1))


class ConfigTest(unittest.TestCase):
    def test_load_config_rebases_evolution_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "context-engine.toml"
            cfg_path.write_text(
                'name = "x"\n\n[style_evolution]\nenabled = true\nmode = "heuristic"\n'
                'session_root = "sessions"\nout_dir = "evolution"\nagents_file = "../AGENTS.md"\n'
                'min_messages = 5\nbudget_tokens = 300\n',
                encoding="utf-8",
            )
            cfg = load_config(cfg_path)
            ev = cfg.style_evolution
            self.assertTrue(ev.enabled)
            self.assertEqual(ev.min_messages, 5)
            self.assertEqual(ev.budget_tokens, 300)
            self.assertEqual(Path(ev.session_root), Path(tmp) / "sessions")
            self.assertEqual(Path(ev.out_dir), Path(tmp) / "evolution")
            self.assertEqual(Path(ev.agents_file).resolve(), (Path(tmp).parent / "AGENTS.md").resolve())

    def test_to_toml_roundtrip(self):
        cfg = load_config(Path(__file__).resolve().parents[1] / "examples" / "context-engine.toml")
        cfg.style_evolution.enabled = True
        cfg.style_evolution.out_dir = "/tmp/x"
        text = cfg.to_toml()
        self.assertIn("[style_evolution]", text)
        self.assertIn('out_dir = "/tmp/x"', text)


if __name__ == "__main__":
    unittest.main()
