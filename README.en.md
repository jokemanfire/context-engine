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

## Static vs dynamic sources

Every source is one of two classes, and the class decides *when the index has to
be rebuilt*, not how it is parsed:

- **static** — changes only when an operator edits it: project docs, instruction
  files, skill manuals. Index once; `refresh` only rescans files whose
  `(mtime, size)` changed.
- **dynamic** — changes while the engine runs: session logs that append and
  memory files the agent rewrites. Needs a refresh (on demand, on an interval,
  or on append); an append-only session only reads the new bytes.

Adapters declare a default (`files` / `skills` are static; `memory` / `session` /
`dsh_session` are dynamic), and a source can override it with
`class = "static"` or `class = "dynamic"` in its `[[sources]]` entry; omitting it
means `auto` (follow the adapter).

The split is visible from outside:

- `GET /v1/sources` (`ctxe sources`) carries `class`, `chunks` and `tokens` per
  source, plus a `by_class` split.
- `GET /v1/stats` (`ctxe stats`, MCP `context_stats`) adds `by_class` with
  sources / chunks / tokens per class.
- `search` and `assemble` take `classes` (HTTP also accepts `class`) to stay
  inside one class, and the MCP server gained a `context_sources` tool.
- Each chunk's `metadata` records `source_class` and `source_key`, so a pack
  shows which lines are operator-owned rules and which came from runtime
  content.
- An assembled pack carries `by_class`: how many chunks and tokens it spent on
  static vs dynamic input (in `/v1/assemble` JSON and text responses).

Refresh follows the classes: with `auto_refresh = true`, a search rescans
dynamic inputs only (static content changes when a human edits it); add
`auto_refresh_static = true` to include them, and a stack with no dynamic source
falls back to a full refresh. `POST /v1/reindex` accepts `classes`, and
`ctxe serve --watch` refreshes dynamic inputs unless `--watch-class` says
otherwise.

## Self-evolution (opt-in, off by default)

The engine can learn per-kind ranking weights from feedback, but only when the
operator turns it on:

```toml
[evolution]
enabled = false        # default: nothing is recorded, learned, or promoted
min_samples = 20       # refuse to promote below this many samples
ema_alpha = 0.20       # how far each step moves toward the target
max_step = 0.20        # a single promote changes each weight by at most ±20%
```

With it enabled, `assemble` returns a `pack_id`; `POST /v1/feedback`
(`context_feedback` over MCP) reports which chunks were used, cited, edited, or
rejected. `GET /v1/evolution` shows the version, samples, weights and history,
`POST /v1/evolution/preview` computes a candidate without applying it, and
`POST /v1/evolution/promote` applies it, bumps the version, and keeps the last
five versions for rollback. While disabled, the write endpoints answer
`409 EvolutionDisabled`, packs carry no id, and no state file is written.

Deliberately narrow: only ranking weights move — never code, prompts,
`MEMORY.md`, or skills; feedback must be an external signal rather than the
model grading itself; `min_samples` and `max_step` bound how far one batch of
feedback can push the order.

## Quick start

```bash
python -m pip install -e .
ctxe -c examples/context-engine.toml stats
ctxe -c examples/context-engine.toml pack "how is the token budget enforced" --budget 600
ctxe distill --queries-file examples/queries.txt --out data/ctx-sft.jsonl
ctxe train --dataset data/ctx-sft.jsonl --dry-run
```

## Status

150 tests, no runtime dependencies, no trained weights included.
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
| [OpenViking](https://github.com/volcengine/OpenViking) | A context database: resources, memory, **skills** and sessions under `viking://` | Directory summaries (`.abstract.md` L0 / `.overview.md` L1 / source L2) + directory-scoped semantic search; sessions archive into editable Markdown memories | **Heavy positioning overlap.** The difference is form: it is a server (AGPLv3, needs an embedding model + VLM, plugins for 15 clients incl. DSH); this engine is a zero-dependency library that does no extraction, rewrites no request, and only ranks/assembles with a hard budget and file-level provenance |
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

**Versus OpenViking** — the closest one, and the overlap is real, so no hand-waving:
it turns context into a **database** (`viking://` tree; resources, memories and skills are files;
directories carry L0/L1/L2 summaries; committing a session archives it and extracts editable
Markdown memories; retrieval scopes to a directory). Its sweet spot is an agent that tidies up
after itself and gets better across sessions.

This engine is a **library plus an assembler**: no extraction, no request rewriting, no server
component — just ranking, dedupe and a hard budget over files that already exist, with provenance
back to the file and section. Pick accordingly:

| Constraint | Pick |
|---|---|
| Multi-user, admin surface, agent grows its own memory | **OpenViking** (it also has managed hosting and public benchmarks) |
| Embed in an existing harness, zero deps, material already in files, auditability + hard budget | **this engine** |
| A skill must run whole, never half | **this engine** (`fidelity=exact`) |
| Both | combine: feed its `memories/`, `skills/` in as `memory`/`skills` sources |

Honest gap: it has ~15 client plugins (DSH included), a Studio admin surface, DolphinBench 79.2%,
multi-tenancy and ACLs; this repo has 90 tests and one deployment's measurements. **It wins on
product completeness; this engine wins on embedding cost and auditability.**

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
| [OpenViking](https://github.com/volcengine/OpenViking) | layered on-demand reads (L0→L1→L2) + directory-scoped retrieval; DolphinBench 475/600 (79.2%, 33.6 s/task), LoCoMo/tau2-bench in its report | n/a | sessions are archived and readable, not byte-restorable by id | context database: organise, summarise, retrieve, evolve memory |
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

## Built-in benchmark: `ctxe bench`

Public leaderboards (DolphinBench and friends) measure an **agent with memory**
finishing office tasks: real agent, real model, simulated apps, certified
grader, and they report an end-to-end task pass rate.

`ctxe bench` measures the half this engine is responsible for — retrieval and
assembly — offline, deterministically, reproducibly:

- 3 simulated users × N dated records (mail / calendar / doc / chat), Chinese text
  with English identifiers;
- one question per record, whose answer exists **only in the corpus and never in
  the question** — the "fails without memory" property, re-checked every run
  against an empty corpus (measures 0%);
- grading by **provenance** (the file the record lives in), not by substring
  anywhere — otherwise a shared name credits the wrong record;
- same seed, same corpus, same numbers.

```bash
ctxe bench --per-persona 30 --budget 400
ctxe bench --json --out bench.md
ctxe bench --min-recall 0.9        # usable as a regression gate
```

Default run (seed 7, 30 records per user, budget 400):

| metric | value |
|---|---|
| recall@1 / @3 / @5 | **61.3% / 88.0% / 96.0%** |
| MRR | 0.744 |
| **answer in pack** (within budget) | **100%** |
| pack tokens (median) | 379 |
| search latency (median) | 2.8 ms |
| discrimination vs 20 unanswerable questions (AUC) | 1.000 |
| recall with an empty corpus | **0%** |

Different measurement object from a leaderboard's end-to-end pass rate, so the
two are not compared here. What this run reports is whether the right fact lands
inside the budget, how precisely, and at what token cost.

## DeepSeek Harness (dsh)

DSH stores each session as an append-only JSONL log (`session.v3.jsonl`: a header
line followed by `turn/start`, `user/message`, `assistant/message`, `turn/end`
events). The engine reads those logs as a `session` source; no DSH change needed.

```bash
# --home is the DSH deployment root that holds the session-log root;
# the workspace comes from DSH_WORKSPACE or the current directory.
ctxe init --preset dsh --home ~/.dsh --dir .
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
`context_compress`, `context_decompress`, `context_archive_search`,
`context_cache_report`, `context_stats`, `context_sources` and `context_feedback`.
The preset indexes DSH's assets; the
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
which also answers `OPTIONS` preflight. Bodies over 2 MB (or the `--max-body` value) get `413` without being read; malformed JSON or out-of-range fields get `400`; a known route with
the wrong method gets `405`; unknown paths get `404`. `/metrics` serves Prometheus text (`ctxe_chunks`, `ctxe_requests_total`,
`ctxe_responses_total{status=...}`, duration sum/count, `ctxe_inflight`).
`--access-log` writes one line per request to stderr, idle connections time out
after 30 seconds, `SIGTERM`/`SIGINT` drain the server, and binding a non-loopback address without a token
prints a startup warning.

### Index cache

By default every start scans all sources. For a large workspace, persist the
chunk index to a local SQLite file:

```toml
[engine]
cache_path = "/var/lib/ctxe/index.sqlite"   # or --cache /var/lib/ctxe/index.sqlite
```

On start the engine fingerprints every source file (`mtime` + `size`, plus the
source configuration) and loads the cached chunks when nothing changed, without
reading file contents. A changed, added or removed file invalidates the
fingerprint and falls back to a full scan that rewrites the cache. A corrupt,
read-only or unwritable cache falls back silently: it is an optimization, never
a correctness dependency. After an incremental refresh (`serve --watch`,
`/v1/reindex`) the new state is written back for the next process.

### Install as a DSH plugin

The repository ships a DSH bundle in [`dsh-plugin/`](dsh-plugin/). With Python
3.10+ and a `ctxe` from this repository, install the engine and then the bundle:

```bash
pipx install git+https://github.com/jokemanfire/context-engine
dsh plugin --profile web add github:jokemanfire/context-engine#path:/dsh-plugin
```

The bundle is a thin bridge: it starts `ctxe mcp` through DSH's MCP client and
does not include the engine. See [`dsh-plugin/README.md`](dsh-plugin/README.md)
for `CTXE_BIN`, `CTXE_CONFIG` and the other configuration options. The PyPI
package named `context-engine` is a different project.
