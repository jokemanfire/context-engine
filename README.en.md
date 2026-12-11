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
| [OpenViking](https://github.com/volcengine/OpenViking) | Everything an agent knows (resources, memory, skills, sessions) as one searchable context database | `viking://` virtual filesystem + L0/L1/L2 layered summaries, session auto-compression with memory extraction, VikingDB semantic search | **Same 'unify the context' goal**, but database/server-first and extraction-based; this engine is a library + assembler over human-maintained files |
| [billion-context](https://github.com/ranxianglei/billion-context) | Keep long sessions inside the window | Proxy folds message ranges into summaries, prefix-cache friendly | It compresses **history**, this engine assembles **material**; stackable |
| [Mem0](https://docs.mem0.ai/) | Remember facts across sessions | Extraction model → vector store + entity graph, single-pass ADD-only | Produces memory; feed its export as a `memory` source |
| [Letta (MemGPT)](https://github.com/letta-ai/letta) | Self-editing memory for stateful agents | LLM-OS tiers: resident memory blocks + archival/recall stores | Produces memory blocks; this engine reads human-maintained files instead |
| [Zep / Graphiti](https://github.com/getzep/graphiti) | Facts that change over time | Bi-temporal knowledge graph, real-time incremental updates | Owns temporal truth; this engine decides what enters the prompt |
| [ACE](https://github.com/kayba-ai/agentic-context-engine) | Agents that improve from feedback | Evolving in-context Skillbook | Produces skills; load a skillbook as a `skills` source |

Three differences that matter:

1. **Extraction vs assembly.** Mem0/Letta/Zep/OpenViking spend an LLM call writing memory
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

**Versus OpenViking**: it turns context into a database — a `viking://` file tree with L0/L1/L2
layered summaries, semantic search, and end-of-session compression that extracts long-term
memory. The upside is an agent that tidies up after itself and accumulates across sessions; the
cost is a server component, an LLM write, and memory entries that do not carry a file citation.
This engine is the opposite trade: no database, no extraction, just ranking/deduping/budgeting
files that already exist, so every block points back to a file and section. Pick this engine when
the material already lives in files and must be auditable; pick OpenViking when you want the agent
to grow memory by itself — or combine them, feeding its memory directory in as a `memory` source.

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

### Key metrics: against other context engines

| Engine | Token savings (public claim) | Prompt cache | Restorable compression | What it optimises |
|---|---|---|---|---|
| **This repo** | pack **389 tok/request** (budget 400); **3.7×** cheaper than top-3 concatenation, **12.3×** than whole files | **98.2%** (provider-reported) | ✅ byte-exact `decompress(id)` | which material goes into one request |
| [OpenViking](https://github.com/volcengine/OpenViking) | no unified token percentage; saves window via L0/L1/L2 layered reads + semantic search; tau2-bench experience memory +6.87pp (retail) / +11.87pp (airline) | n/a | ❌ (memory entries) | context database: organise, summarise, retrieve |
| [billion-context](https://github.com/ranxianglei/billion-context) | **5×** (compression proxy) | **96–99%** (self-reported) | ✅ by range | keep long sessions inside the window |
| [Mem0](https://arxiv.org/abs/2504.19413) | **>90%** vs full context, p95 latency −91% | n/a | ❌ | remember facts across sessions |
| [Zep / Graphiti](https://arxiv.org/abs/2501.13956) | third-party: **−98.6%** tokens, 11× faster (DMR) | n/a | partial (temporal graph) | facts that change over time |
| [Letta (MemGPT)](https://github.com/letta-ai/letta) | no unified token metric | n/a | ❌ | self-editing agent memory |
| [ACE](https://arxiv.org/abs/2510.04618) | no token metric; AppWorld +10.6%, latency −86.9% | n/a | ❌ | improve from execution feedback |

The row for this repo is **measured on a deployment**; the others are the public numbers from
their own papers/READMEs — this repository has not benchmarked them. The measures differ
(proxy compression / full-context comparison / assembly / memory extraction), so only ratios
inside one row are comparable.

**This repo, raw numbers** (same 10 queries, budget 400): pack median **389 tok**; top-3
concatenation 1,442 tok (3.7×); whole files 12.3× median (118× worst); compression
1108→389 extractive, 1173→192 via the `llm` backend.

**Prompt cache** (provider-reported, 7,037 requests / 95 sessions): **98.2%**, one prefix
break. 97.85% vs 98.59% before/after disabling billion-context; 99.00% vs 98.62% in the same
session-size bucket — inside workload noise, i.e. assembly and compression did **not** break it.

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
