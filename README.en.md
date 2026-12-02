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

80 tests, no runtime dependencies, no trained weights included.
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

### Publish as a DSH plugin

`dsh-plugin/` is a publishable **DSH bundle**: its `cordis.patch.yml` inserts a
`@deepseek-ai/dsh-mcp-manager/server` row, so DSH agents get the engine through
MCP (`context_search`, `context_assemble`, `context_compress`, `context_stats`).

```bash
pip install context-engine
cd dsh-plugin && npm publish --access public
dsh plugin --profile web add dsh-plugin-context-engine
```

A local checkout installs with `dsh plugin --profile web add
link:/path/to/context-engine/dsh-plugin`. `CTXE_BIN` and `CTXE_CONFIG` choose the
executable and config file; see [`dsh-plugin/README.md`](dsh-plugin/README.md).

#### Get listed in Discover

DSH's official recommendation list only carries `@deepseek-ai/*` bundles. A
third-party bundle reaches users through a **plugin market index**: one JSON
file listing installable bundles with their versions, icons, and compatibility.
This repository ships one; add it under **Plugins → Discover → Add index
source** (a jsDelivr `@main` address, reachable where GitHub raw is not):

```text
https://fastly.jsdelivr.net/gh/jokemanfire/context-engine@main/market/index.json
```

The listed version is a **Git source** (`778e6a1` plus `path:/dsh-plugin`), so no
npm release is required first, and installing it runs
`dsh plugin add git+https://github.com/jokemanfire/context-engine.git#778e6a1&path:/dsh-plugin`.
`market/plugins.txt` is the generator input; after a version change, rerun from a
DSH checkout:

```sh
pnpm --filter @deepseek-ai/dsh-plugin-market-generator start \
  --input <repo>/market/plugins.txt --output <repo>/market/index.json \
  --title "jokemanfire DSH plugins"
```

The generator lists only versions that declare `dsh.bundle` and are not `private`,
and validates its output with `dsh-plugin-market-index` before writing it.
