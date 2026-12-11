# Context Engine

## No memory. No skills. Just context.

> Memory expires, skills go stale, and the model only ever eats one thing: context.
> This does not delete `MEMORY.md` or `SKILL.md`; it stops building a separate
> retrieval, packing and budgeting pipeline for each of them.

Context Engine turns them into one `ContextChunk` representation and one assembler
(rank → dedupe → token budget), exposed through four thin interfaces:

- Python API
- `ctxe` CLI
- HTTP/JSON
- MCP (stdio)

It also ships a distillation interface: context packs → SFT jsonl → LoRA small model,
with a single runtime contract `compress(text, max_tokens) -> str`.

## Why unify

The artifacts differ in lifecycle and governance, not in architecture. Encode the
difference as `kind / scope / priority / provenance` metadata and share one ranker,
one dedupe pass, one hard budget, one distillation path. Separate systems duplicate
facts, each estimate tokens differently, and cannot be compressed as a whole.

## Quick start

```bash
python -m pip install -e .
ctxe -c examples/context-engine.toml stats
ctxe -c examples/context-engine.toml pack "how is the token budget enforced" --budget 600
ctxe distill --queries-file examples/queries.txt --out data/ctx-sft.jsonl
ctxe train --dataset data/ctx-sft.jsonl --dry-run
```

## Status

90 tests, no runtime dependencies, no trained weights included.
Session transcripts support two granularities: `window` (default, N turns per
chunk) and `line` (one chunk per JSONL line, append-only with stable ids).
They are indexed incrementally: file `(mtime, size)` signatures,
per-file chunk replacement, optional throttled auto-refresh and `serve --watch`.
Retrieval is pluggable (BM25 / entity graph / vector baseline / `module:Class`
plugins) with explainable weighted or RRF fusion.
Strict content (skills, rules, facts, code fences) is `fidelity=exact`: assembled
atomically and compressed byte-for-byte or not at all. Skills also declare tools
and resources; the assembler drops a skill whose tools are unavailable instead of
sending a half-runnable procedure.
Ranking is lexical (BM25-lite); embeddings are a planned, isolated channel.
See `docs/ARCHITECTURE.md` and `docs/DISTILLATION.md`.

Apache-2.0. Community proposal: `docs/PROPOSAL.md`.

## How it relates to other context / memory systems

One line: **memory systems decide what to remember; this engine decides what to send
this turn.** They compose rather than compete — a memory system produces facts, this
engine assembles them with skills, sessions and docs under one budget, and can name
the file and section each block came from. Third-party descriptions below summarise
their own documentation; this repository has not benchmarked them.

| Project | What it solves | Core mechanism | Relationship to this engine |
|---|---|---|---|
| **context-engine (this repo)** | Which context goes to the model now, and how many tokens each gets | One `ContextChunk` + rank + near-dup suppression + hard budget + provenance | — |
| [billion-context](https://github.com/ranxianglei/billion-context) | Keep long sessions inside the window | Proxy folds message ranges into summaries, prefix-cache friendly | It compresses **history**, this engine assembles **material**; stackable |
| [Mem0](https://docs.mem0.ai/) | Remember facts across sessions | Extraction model → vector store + entity graph, single-pass ADD-only | Produces memory; feed its export as a `memory` source |
| [Letta (MemGPT)](https://github.com/letta-ai/letta) | Self-editing memory for stateful agents | LLM-OS tiers: resident memory blocks + archival/recall stores | Produces memory blocks; this engine reads human-maintained files instead |
| [Zep / Graphiti](https://github.com/getzep/graphiti) | Facts that change over time | Bi-temporal knowledge graph, real-time incremental updates | Owns temporal truth; this engine decides what enters the prompt |
| [ACE](https://github.com/kayba-ai/agentic-context-engine) | Agents that improve from feedback | Evolving in-context Skillbook | Produces skills; load a skillbook as a `skills` source |

Three differences that matter:

1. **Extraction vs assembly.** Mem0/Letta/Zep spend an LLM call writing memory
   (extract, merge, resolve conflicts). This engine does not extract: memory is
   markdown, so what changed and where it came from stay visible. The cost is manual
   upkeep; the benefit is that no model can invent a memory you never wrote.
2. **A skill is a procedure, not a paragraph.** Pipeline-shaped memory layers have no
   notion of a skill. Here `SKILL.md` is `fidelity=exact`: assembled whole or dropped
   whole, and dropped outright when its declared tools are unavailable — never a
   half-runnable procedure.
3. **The budget is an assertion, not a target.** `used_tokens <= budget_tokens`;
   blocks that do not fit carry `reason=budget` instead of being truncated, and strict
   content that cannot fit raises `ProtectionError`.

What this repository deliberately does not do: extract memory (hallucination risk,
lost provenance), ship a vector database (embeddings are an isolated plugin channel),
or rewrite the model request (read-only MCP/CLI/HTTP, no proxy).

## Measured on one real deployment (not a benchmark)

One dev machine, one real corpus: DSH session transcripts + an internal knowledge
base + 36 skills + local profile config. Numbers below are measured on that
deployment, not a cross-project benchmark; a different corpus or machine moves
them.

| Metric | Value | Conditions |
|---|---|---|
| Corpus | **4,586 chunks / 2.58M tokens** | session 1966 / docs 2015 / skills 600 / config 5 |
| Cold index | 12.7s | 162 zstd session logs decompressed + full chunking |
| Warm start (cached) | **0.65s** | only files whose `(mtime, size)` changed (`--state`) |
| Single search | ≈1.0s | bm25 + entity, RRF fusion |
| Assemble a pack | 1.5s | 2400-char windows, dedupe capped at top-400 |
| Entity index build | 3.39s | 4,586 chunks / 205k entities (was 8.15s / 337k) |
| Compress (extractive) | 1108 → **389** tokens | session pack, 27% kept |
| Restore | byte-identical | `decompress(id) == original` |
| Compression fidelity | `fact_recall` 0.66 / 0.28 | session pack / dense table doc — the extractive ceiling |
| Compress (LLM backend) | 1173 → **192** tokens | local stub endpoint, no external network |
| Prompt-cache hit | **98.2%** | provider-reported, 7,037 requests over 95 sessions, 1 prefix break |

Two of these deserve a note:

- **12.7s cold / 0.65s warm** comes from the persisted index cache (file signatures
  travel with the chunks), not from a smaller corpus.
- **98.2% prompt-cache hit** is provider-reported (`cacheRead / (input + cacheRead)`),
  which is the evidence that assembling and compressing did not break the session's
  KV cache: one prefix break across 95 sessions.

### The two numbers people compare: tokens and cache hits

**Token spend** (10 real queries, budget 400):

| Measure | Median | vs the pack |
|---|---|---|
| `used_tokens` of the assembled pack | **389 tok** (hard cap 400) | 1× |
| Top-3 hits concatenated, no assembly/dedupe/truncation | 1,442 tok | **3.7×** cheaper |
| Whole files the hits came from (docs) | — | **12.3×** median, 118× worst |
| Entire corpus | 2.58M tok | — |

The pack cap is `budget_tokens`, not "as small as possible": blocks that do not fit are
recorded with `reason=budget`, so "used 389" is not the same claim as "only needed 389".
Compression: 1108→389 (35%) extractive, 1173→192 through the `llm` backend on a stub.

**Prefix-cache hit rate** (provider-reported, not estimated):

| Scope | Hit rate | Prefix breaks |
|---|---|---|
| Deployment, last 14 days | **98.2%** (7,037 requests / 95 sessions) | 1 |
| Sessions before billion-context was disabled (10,862 req) | 97.85% | 1 |
| Sessions after (214 req) | 98.59% | 0 |
| Same-size bucket (>300 requests) | 99.00% before / 98.62% after | 0 |

Read it as **"assembly and compression did not break the cache"** (one break in 7,037
requests), not as a win over another engine: the 0.7pp gap is inside workload noise.
billion-context advertises 96–99%; this repository has not re-measured it.

These are not same-task A/B numbers: the engine is global, so both engines cannot be
toggled inside one session. The cache rows are a before/after natural experiment; the
token rows compare three ways of gathering the same material.

## DeepSeek Harness (dsh)

DSH stores each session as an append-only JSONL log (`session.v3.jsonl`: a header
line followed by `turn/start`, `user/message`, `assistant/message`, `turn/end`
events). The engine reads those logs as a `session` source; no DSH change needed.

```bash
# --home is the DSH deployment root that holds the session-log root;
# the workspace comes from DSH_WORKSPACE or the current directory.
ctxe init --preset dsh --home ~/.dsh -o context-engine.toml
ctxe -c context-engine.toml stats
```

The `dsh` preset wires three sources: workspace instructions (`AGENTS.md`,
`CLAUDE.md`, exact), project docs (`docs/`), and the session logs (windowed
`kind=session` chunks). Two boundaries: DSH's JSONL backend defaults to
Zstandard compression, so set `compression: 'none'` or the logs are skipped;
and only message events become chunks, so orchestration events never enter the
context.

The other direction is to mount the engine as an MCP server for DSH agents
(`ctxe mcp`), which exposes `context_search`, `context_assemble`,
`context_compress` and `context_stats`. The preset indexes DSH's assets; the
MCP server lets an agent ask for a cited pack on demand. Out of scope: changing
DSH's assembly or compaction, write-back, or importing its context plugins —
this repository keeps one intermediate representation and one assembler.

A runnable example (the DSH manager row plus one real initialize/tools/list/tools/call
session) lives in [`examples/dsh-mcp/`](examples/dsh-mcp/).

#### Production

The server listens on `127.0.0.1` with no authentication by default. For any
non-loopback deployment, set a token:

```bash
export CTXE_TOKEN=$(openssl rand -hex 32)
ctxe serve --host 0.0.0.0 --port 8787 --token "$CTXE_TOKEN"
```

Every route except `/healthz` and `/v1/health` then requires
`Authorization: Bearer <token>` (constant-time comparison), otherwise `401`
with `WWW-Authenticate`. CORS is off unless `--allow-origin` names one origin,
which also answers `OPTIONS` preflight. Bodies over 2 MB get `413` without
being read; malformed JSON or out-of-range fields get `400`; a known route with
the wrong method gets `405`; unknown paths get `404`. `--access-log` writes one
line per request to stderr, and binding a non-loopback address without a token
prints a startup warning.
