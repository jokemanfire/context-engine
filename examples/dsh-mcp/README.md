# 把 Context Engine 挂进 DeepSeek Harness（dsh）

这个示例演示**第二种接法**：不是把 DSH 的日志读进来，而是把 `ctxe mcp` 挂成 DSH 的一个 MCP server，
让 DSH 的 agent 在动手之前先要一个带出处的上下文包。

引擎本身零依赖；`demo_client.py` 也只用标准库，所以没有装 DSH 也能验证整条链路。

```
examples/dsh-mcp/
├── context-engine.toml   # 引擎配置（示例数据，换成你的工作区）
├── cordis.patch.yml      # DSH 侧的 manager 行
└── demo_client.py        # 一次真实的 initialize → tools/list → tools/call
```

## 1. 在 DSH 里注册

把 `cordis.patch.yml` 里的行并进一个 DSH profile（或直接写进 `cordis.yml` 的 manager 条目）：

```yaml
- id: mcp
  name: '@deepseek-ai/dsh-mcp-manager'
  inject: [credentials]
  config:
    servers:
      context-engine:
        transport: stdio
        command: ctxe
        args: ['mcp', '-c', '/absolute/path/to/examples/dsh-mcp/context-engine.toml']
```

`dsh-mcp-manager` 会为每个条目挂一个 `dsh-mcp-client`，因此 `context_search` /
`context_assemble` / `context_compress` / `context_decompress` / `context_archive_search` /
`context_cache_report` / `context_stats` 会出现在能调用工具的 agent 的工具表里；
`/mcp` 设置页可以看连接状态并 `probe` 这个 server。

## 2. 不装 DSH 也能先验一遍

```bash
cd examples/dsh-mcp
PYTHONPATH=../../src python3 demo_client.py
```

它起一个 `ctxe mcp` 子进程，走的是和 `dsh-mcp-client` 完全相同的 JSON-RPC 序列：

```text
-> {"jsonrpc":"2.0","id":1,"method":"initialize",...}
<- {"jsonrpc":"2.0","id":1,"result":{"protocolVersion":"2024-11-05","capabilities":{"tools":{"listChanged":false}},"serverInfo":{"name":"context-engine","version":"0.1.0"}}}
-> {"jsonrpc":"2.0","method":"notifications/initialized"}
-> {"jsonrpc":"2.0","id":2,"method":"tools/list"}
<- tools: ['context_search', 'context_assemble', 'context_compress', 'context_decompress', 'context_archive_search', 'context_cache_report', 'context_stats']
-> {"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"context_assemble","arguments":{"query":"上下文引擎如何控制预算","budget_tokens":400}}}
<- {"jsonrpc":"2.0","id":3,"result":{"content":[{"type":"text","text":"[context-pack] query=\"上下文引擎如何控制预算\" budget=400 used=264 chunks=2\n--- [session] session-2026-11-29 / window 1 ..."}]}}
```

装配结果（截断自真实输出）：

```text
[context-pack] query="上下文引擎如何控制预算" budget=400 used=264 chunks=2
--- [session] session-2026-11-29 / window 1 @ session-2026-11-29.jsonl#window 1
user: 记忆、skill、会话上下文都是文本，为什么不统一成一个上下文引擎？
assistant: 可以。三者只差生命周期和治理策略，用 kind/scope/priority 描述即可，底层保留一个装配器。
...
--- [session] session-2026-11-29 / window 2 @ session-2026-11-29.jsonl#window 2
user: 预算怎么控制？
assistant: 排序后按 token 预算贪心装箱，超预算的块记录 reason=budget；近重复块按 Jaccard 去重。
```

`used=264` 是硬预算的执行结果：400 的预算只用了 264，因为超出的块按 `reason=budget` 被跳过，
而不是被截断。

## 3. 什么时候用哪种接法

| 目标 | 接法 |
| --- | --- |
| 让 agent 主动要上下文（先查再答） | `ctxe mcp`（本示例） |
| 把 DSH 的历史/工作区资产纳入索引 | `ctxe init --preset dsh`（见主 README） |
| 两者都要 | 同时用：preset 负责索引，MCP 负责按需取 |

## 边界

- 引擎是**只读**的：MCP 接口只暴露 search / assemble / compress / stats，没有写工具。
- 一次 `tools/call` 返回的是**渲染好的文本**（带 provenance），不是结构化 JSON；需要结构化时用 CLI 的 `--json`。
- 示例配置指向仓库自带的 `examples/demo_data`，不是真实 DSH 部署；换成你自己的路径即可。
