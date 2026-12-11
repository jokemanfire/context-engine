"""Prompt-cache accounting from session logs.

Prefix caching is the thing a "context compressor" is accused of breaking, so
it has to be measurable: these tests pin the arithmetic (cacheRead over billed
prompt) and the prefix-break detector.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from context_engine.session_stats import cache_report, iter_samples, session_logs


def _event(read: int, write: int, prompt: int, out: int = 10, t: int = 1) -> dict:
    return {
        "type": "assistant/message",
        "time": t * 1000,
        "data": {
            "usage": {
                "inputTokens": prompt,
                "outputTokens": out,
                "cacheReadTokens": read,
                "cacheWriteTokens": write,
                "totalTokens": prompt + out + read + write,
            }
        },
    }


class SessionStatsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.session_dir = self.home / "sessions" / "--ws--" / "session-abc"
        self.session_dir.mkdir(parents=True)
        self.log = self.session_dir / "session.v4.jsonl"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _write(self, events: list[dict]) -> None:
        self.log.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")

    def test_hit_rate_and_prefix_break(self) -> None:
        self._write(
            [
                _event(0, 0, 1000, t=1),  # cold: full prompt billed
                _event(900, 0, 100, t=2),  # warm: 90% cached
                _event(0, 0, 1000, t=3),  # prefix broke
                _event(950, 0, 50, t=4),
            ]
        )
        samples = list(iter_samples(self.log))
        self.assertEqual(len(samples), 4)
        report = cache_report(self.home, days=None)
        self.assertEqual(report["requests"], 4)
        self.assertEqual(report["cache_read_tokens"], 1850)
        self.assertEqual(report["billed_prompt_tokens"], 1000 + 1000 + 1000 + 1000)
        self.assertAlmostEqual(report["hit_rate"], 1850 / 4000, places=4)
        self.assertEqual(report["prefix_breaks"], 1)

    def test_sessions_are_separate(self) -> None:
        other = self.home / "sessions" / "--ws--" / "session-xyz"
        other.mkdir(parents=True)
        (other / "session.v4.jsonl").write_text(json.dumps(_event(500, 0, 500)) + "\n", encoding="utf-8")
        self._write([_event(1000, 0, 0)])
        report = cache_report(self.home, days=None)
        self.assertEqual(report["sessions"], 2)
        names = {row["session"] for row in report["top_sessions"]}
        self.assertEqual(names, {"session-abc", "session-xyz"})

    def test_non_message_events_are_ignored(self) -> None:
        self._write(
            [
                {"type": "step/start", "data": {"usage": {"inputTokens": 99, "cacheReadTokens": 0}}},
                {"type": "assistant/message", "data": {"usage": None}},
                _event(100, 0, 100),
            ]
        )
        report = cache_report(self.home, days=None)
        self.assertEqual(report["requests"], 1)

    def test_missing_home_is_empty_not_crash(self) -> None:
        report = cache_report(self.home / "nope", days=1)
        self.assertEqual(report["requests"], 0)
        self.assertEqual(report["hit_rate"], 0.0)
        self.assertEqual(session_logs(self.home / "nope"), [])


if __name__ == "__main__":
    unittest.main()
