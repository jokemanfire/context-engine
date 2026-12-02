#!/usr/bin/env python3
"""One real MCP session against `ctxe mcp`, with no third-party client.

Spawns the stdio server, runs initialize -> tools/list -> tools/call
(context_assemble), and prints every JSON-RPC exchange. This is the same
sequence dsh-mcp-client performs when it mounts the server.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SERVER = [sys.executable, "-m", "context_engine.interfaces.cli", "mcp", "-c", str(HERE / "context-engine.toml")]


def send(process: subprocess.Popen, message: dict) -> None:
    process.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
    process.stdin.flush()
    print("->", json.dumps(message, ensure_ascii=False))


def receive(process: subprocess.Popen) -> dict:
    line = process.stdout.readline()
    if not line:
        raise SystemExit("server closed the stream")
    message = json.loads(line)
    print("<-", json.dumps(message, ensure_ascii=False)[:400])
    return message


def main() -> int:
    process = subprocess.Popen(
        SERVER,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env={"PYTHONPATH": str(HERE.parents[1] / "src"), "PATH": "/usr/bin:/bin"},
    )
    try:
        send(process, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "dsh-demo", "version": "0"},
        }})
        receive(process)
        send(process, {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})

        send(process, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        tools = receive(process)["result"]["tools"]
        print(f"   tools: {[tool['name'] for tool in tools]}")

        send(process, {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
            "name": "context_assemble",
            "arguments": {"query": "上下文引擎如何控制预算", "budget_tokens": 400},
        }})
        result = receive(process)["result"]
        print("\n=== assembled pack ===\n" + result["content"][0]["text"])
        return 0 if not result.get("isError") else 1
    finally:
        process.stdin.close()
        process.wait(timeout=10)


if __name__ == "__main__":
    raise SystemExit(main())
