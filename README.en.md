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

54 tests, no runtime dependencies, no trained weights included.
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
