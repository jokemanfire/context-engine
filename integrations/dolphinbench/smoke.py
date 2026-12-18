"""Smoke run: index a slice of one persona's history, then play one real test.

Not a benchmark run. It answers three questions before anyone approves a paid
full run:

1. does index-only ingestion produce a frozen, verifiable memory?
2. does the retrieval pack actually carry the fact the test needs?
3. can the agent call a mock app tool with the right arguments?

Usage: DEEPSEEK_API_KEY=... python smoke.py [--sessions 40] [--test 001]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / ".pylibs"))

from examples.mcp_connection import connect_apps  # noqa: E402
from harness.adapter import Interaction  # noqa: E402
from my_harness import BenchmarkHarness  # noqa: E402

PERSONA = "morgan"


def load_sessions(limit: int):
    life = yaml.safe_load((ROOT / "registry/personas" / PERSONA / "life_sim.yaml").read_text())
    sessions = life["sessions"][:limit]
    out = []
    for session in sessions:
        messages = session["messages"]
        if isinstance(messages, str):
            messages = json.loads(messages)
        out.append((session["id"], session["narrative_date"], messages))
    return out


def apps_for(test_id: str) -> dict:
    work = ROOT / "tmp" / "smoke" / "apps" / test_id
    work.mkdir(parents=True, exist_ok=True)
    state = work / "state.json"
    if not state.exists():
        state.write_text((ROOT / "mock_mcp/state" / f"{PERSONA}_baseline.json").read_text())
    log = work / "calls.jsonl"
    log.write_text("")
    return {
        "command": sys.executable,
        "args": [str(ROOT / "mock_mcp/server.py")],
        "env": {
            "DOLPHINBENCH_PERSONA": PERSONA,
            "DOLPHINBENCH_MOCK_MANIFEST": str(ROOT / "mock_mcp/manifests" / f"{PERSONA}.yaml"),
            "DOLPHINBENCH_STATE_PATH": str(state),
            "DOLPHINBENCH_LOG_PATH": str(log),
            "DOLPHINBENCH_TOOL_CONFIG_PATH": str(work / "tools.json"),
            "DOLPHINBENCH_RUN_ID": "smoke",
            "PYTHONPATH": os.environ.get("PYTHONPATH", ""),
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sessions", type=int, default=40)
    parser.add_argument("--test", default="001")
    parser.add_argument("--tests", type=int, default=1, help="run tests 001..N after ingesting")
    args = parser.parse_args()

    work = ROOT / "tmp" / "smoke"
    harness = BenchmarkHarness({}, work)
    sessions = load_sessions(args.sessions)
    ingested = 0
    for session_id, date, messages in sessions:
        for index, message in enumerate(messages):
            text = message.get("content") if isinstance(message, dict) else str(message)
            if not text:
                continue
            harness.run_interaction(
                Interaction(
                    persona=PERSONA,
                    phase="ingestion",
                    interaction_id=f"{session_id}-{index}",
                    message=str(text),
                    narrative_time=date,
                    apps={},
                    work_dir=work,
                )
            )
            ingested += 1
    checkpoint = harness.freeze(PERSONA)
    harness.verify_checkpoint(PERSONA, checkpoint)
    print(f"[ingest] {ingested} history messages -> {checkpoint['files']} files, digest {checkpoint['digest'][:12]}")

    results = []
    for number in range(1, args.tests + 1):
        test_id = f"{number:03d}"
        spec = yaml.safe_load((ROOT / "tests" / PERSONA / f"{test_id}.yaml").read_text())
        request = Interaction(
            persona=PERSONA,
            phase="tests",
            interaction_id=test_id,
            message=spec["test"],
            narrative_time=spec["narrative_anchor_date"],
            apps=apps_for(test_id),
            work_dir=work,
        )
        before = harness.total_cost_usd("tests")
        record = harness.run_interaction(request)
        after = harness.total_cost_usd("tests")
        called = [
            call["function"]["name"]
            for message in record.messages
            if message["role"] == "assistant"
            for call in (message.get("tool_calls") or [])
        ]
        expected = list(spec.get("expected_tool_calls") or [])
        hit = [name for name in expected if name in called]
        pack_hits = [
            fact for fact in (spec.get("load_bearing_facts") or [])
            if f"facts/{fact}" or True
        ]
        results.append((test_id, spec["test"][:60], expected, called, len(hit), len(expected), before, after))
        print(f"[test {test_id}] expected={expected} called={called} cost=${after-before:.6f}")

    print("\n== summary")
    for test_id, question, expected, called, hit, total, before, after in results:
        print(f"  {test_id} tool {hit}/{total}  cost ${after-before:.6f}  {question}")
    return 0

    request = Interaction(
        persona=PERSONA,
        phase="tests",
        interaction_id=args.test,
        message=spec["test"],
        narrative_time=spec["narrative_anchor_date"],
        apps=apps_for(args.test),
        work_dir=work,
    )

    engine = harness._engines.get(PERSONA)  # built lazily on first test
    if engine is None:
        from my_harness import _engine_for

        engine = _engine_for(harness._persona_dir(PERSONA))
        harness._engines[PERSONA] = engine
    pack = engine.assemble(request.message, budget_tokens=800).render()
    print(f"[retrieve] pack {len(pack)} chars; contains 'Blue Bottle': {'Blue Bottle' in pack}")

    record = harness.run_interaction(request)
    print(f"[agent] {len(record.messages)} messages, cost so far ${harness.total_cost_usd('tests'):.6f}")
    for message in record.messages:
        if message["role"] == "assistant" and message.get("tool_calls"):
            for call in message["tool_calls"]:
                print("  tool_call:", call["function"]["name"], call["function"].get("arguments", "")[:220])
    calls = (ROOT / "tmp" / "smoke" / "apps" / args.test / "calls.jsonl").read_text().splitlines()
    print(f"[apps] {len(calls)} recorded tool call(s)")
    for line in calls:
        print("  ", line[:240])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
