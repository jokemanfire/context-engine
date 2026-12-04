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

118 tests, no runtime dependencies, no trained weights included.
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
`context_compress`, `context_stats` and `context_sources`. The preset indexes DSH's assets; the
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
