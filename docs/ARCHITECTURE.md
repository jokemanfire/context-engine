# Architecture

## 1. One intermediate representation

```python
ContextChunk(
    id, kind, title, content,
    scope, priority, tags,
    provenance(path, locator, mtime),
    created_at, updated_at, metadata,
    token_estimate,
)
```

Each chunk also carries a **fidelity** and an optional **group id**:

| fidelity | Derived from | Assembly rule | Compression rule |
|---|---|---|---|
| `exact` | instruction, skill, fact | group atomic; never truncated | copied verbatim; overflow raises |
| `structured` | memory, skill index card | may be trimmed | keys/headers kept, prose shrinks |
| `compressible` | doc, session | may be trimmed | free rewrite |

`group_id` makes a skill atomic: all sections share `skill:<name>`, so the
assembler includes or drops the whole procedure, never half of it.

`id` is content-addressed over kind + source + path + locator + title + content.
Two sources that produce byte-identical chunks collapse at index time; near-duplicates
collapse at assembly time (`dedup.py`, 5-char shingles + Jaccard).

`kind` is closed on purpose: `instruction | memory | skill | session | doc | fact`.
A new storage format should map onto an existing kind first; only a genuinely new
role in the prompt justifies a new kind.

## 2. Sources are adapters, not subsystems

| Adapter | Class | Input | Chunking rule |
|---|---|---|---|
| `memory` | dynamic | `MEMORY.md`, `USER.md`, `memory/*.md` | markdown headings, packed to 1600 chars |
| `skills` | static | `**/SKILL.md` | frontmatter contract + index card + exact heading sections |
| `session` | dynamic | `*.jsonl` | windows of N turns / 2400 chars |
| `files` | static | any text tree | markdown headings, extension + skip-dir filters |

The class answers "does this change while the engine runs?". Static inputs are
operator-edited (docs, instructions, skill manuals): indexing once is enough.
Dynamic inputs change on their own (session logs append, the agent rewrites
memory files), so a long-lived process refreshes them. An adapter declares a
default, and a `[[sources]]` entry can override it with `class = "static"` or
`class = "dynamic"` (`auto`, the default, follows the adapter).

Chunks carry `metadata.source_class` and `metadata.source_key` (the spec that
produced them), which is what `stats.by_class`, `/v1/sources`, `ctxe sources` and
the `classes` filter on `search` / `assemble` read. An assembled bundle reports
its own `by_class` split, so the caller sees the budget share of each class. The classes do not change
ranking or fidelity: they only say where freshness comes from.

### Skill contract

SKILL.md follows the AgentSkills / OpenClaw frontmatter: `name` and `description`
are required; `allowed-tools`, `command-tool`, `license`, `metadata` and the
command-dispatch fields are optional. The adapter also extracts:

- `required_tools`: `allowed-tools` entries (scope stripped: `Bash(git:*)` -> `Bash`),
  `command-tool`, and `mcp__server__tool` references in the body;
- `resources`: `scripts/`, `references/`, `assets/`, `agents/` pointers, checked
  against the skill directory (`missing_resources` + `validation_errors` when absent).

The card is `fidelity=exact` and carries name, when-to-use, tools, resources and
path. It is cheap enough to survive any budget, so a dropped body never hides the
fact that the skill exists or what it needs. Assembly with ``available_tools``
drops groups whose tools are absent and records a warning instead of pretending
the procedure is runnable.

All four adapters emit `ContextChunk`; none of them rank, budget or render. That logic lives
once, in `engine.py`, so every interface inherits identical behavior.

## 3. Retrieval, then scoring

Retrieval is a plugin channel (`retrieval.py`): `bm25`, `entity`, `hash-vector`,
or anything implementing `index()`/`search()` and loaded from `module:Class`.
Channels return calibrated `[0,1]` relevance; they never touch policy or budget.
Multiple channels fuse with weighted scores or RRF.

Only then does the ranker blend policy:

```
score = 0.45 * relevance          # BM25-lite, CJK unigrams+bigrams
      + 0.25 * kind_prior         # instruction 1.0 ... session 0.5
      + 0.15 * recency            # half-life 30 days, provenance.mtime fallback
      + 0.15 * priority           # explicit per-source/per-chunk policy
```

Relevance uses absolute saturation `rel / (rel + 1)` rather than batch
normalization: the best of a set of bad matches must not score 1.0.

With an empty query the weights become `0.4 * kind + 0.3 * recency + 0.3 * priority`,
which is useful for "give me the standing context" requests.

## 4. Assembly invariants

0. Chunks sharing a `group_id` form a unit, ranked by the best member. If any
   member is `exact`, the unit is all-or-nothing and can never be truncated;
   dropping it adds `reason=budget_protected` and a `bundle.violations` entry.
   `on_protected_overflow="raise"` turns that into `ProtectionError`.

1. Sort units by score, then suppress near-duplicates (`dup_threshold`, default 0.85).
2. Greedy pack: `chunk.tokens + 12` header overhead must fit the remaining budget.
3. Rejected chunks are returned in `bundle.dropped` with `reason` in
   `{duplicate, budget}` — never silently dropped.
4. If nothing fits, the top chunk is truncated to the budget and `truncated=True`.
5. `used_tokens <= budget_tokens` always holds.

Rendered packs carry a compact header per chunk:

```
--- [memory] 工作方式 @ MEMORY.md#工作方式
```

Basename + locator is enough for a model to cite; full absolute provenance stays
in `bundle.to_dict()["chunks"][i]["provenance"]`.

## 5. Extension points

| Want to change | Do this | Do not |
|---|---|---|
| New storage format | add `sources/X.py`, map to an existing `Kind` | add a parallel retriever |
| New retrieval signal | implement `Retriever`, configure `[retrieval]` | edit `Ranker` |
| Exact tokens | `set_tokenizer(fn)` | fork the budget logic |
| Semantic retrieval | add an embedding channel to `Ranker` | bypass the bundle |
| Different context model | implement `compress(text, max_tokens)` | change the CLI per model |
| New interface | call `engine.search/assemble` | reimplement ranking |

## 6. Persistence and live refresh

`engine.save(path)` writes versioned JSON (`chunks` + `indexed_at`).
`engine.load(path)` restores it.

Long-running processes do not rebuild the whole index. Each source exposes
`candidate_files()`; the engine stores `(mtime, size)` per file and `refresh()`
re-scans only changed files, replacing chunks by `provenance.path` and removing
chunks for deleted files. Chunks from untouched files keep their identity.

Two triggers:

- `[engine] auto_refresh = true` + `refresh_interval_seconds`: `search()` refreshes
  before ranking, throttled by monotonic time. It scans dynamic sources only;
  `auto_refresh_static = true` includes static ones, and a stack with no dynamic
  source falls back to a full refresh so an edit is never invisible;
- explicit `ctxe serve --watch` loop (`--watch-class` to pick classes) or
  `POST /v1/reindex` (`classes` in the body) under the server lock.

A scoped refresh only advances the signatures of the paths it actually scanned,
and it skips the on-disk cache write: the cache signature describes the whole
index, so a partial scan must not claim the skipped edits are current.

Refresh granularity is a file, but session chunks have two storage granularities:

- `window` (default): N turns per chunk. Appending re-windows the file, so the
  tail window absorbs the new turn.
- `line`: one chunk per JSONL line with `locator=line:<n>`. When a file only grew,
  `Source.scan_append(path, offset)` parses just the new bytes and returns
  `(chunks, consumed)`; the engine keeps old ids and appends. Rewrites fall back
  to a full-file rescan.

`line` is for audit-grade recall and very long transcripts; `window` is for prompt
assembly where surrounding turns matter.

## 7. Self-evolution (opt-in)

`[evolution] enabled = true` turns on a feedback loop over assembled packs:
`assemble` attaches a `pack_id`, callers report used/cited/edited/rejected
chunks, and the store keeps the events plus a versioned `kind_weights` state.
`preview` computes a candidate without writing; `promote` applies it, bumps the
version, and keeps the previous versions for rollback. The ranker is rebuilt
from the stored weights at startup, so a promoted policy survives restarts.

Scope is intentionally tiny: only per-kind prior weights move. The loop never
edits code, prompts, memory files or skills, and every promotion is gated by
`min_samples`, clamped by `max_step`, and recorded with its evidence.

## 8. Failure modes

- Missing paths are skipped, not fatal.
- Unreadable / huge (>1 MB) files are skipped by the adapters.
- Invalid JSONL lines in transcripts are skipped.
- Unknown source `type` raises at startup with the accepted list.
- HTTP bodies are bounded (2 MB) and malformed JSON becomes `{}`.
