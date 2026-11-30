# Distilling a context small model

## Task definition

Given a token-budgeted context pack, produce a shorter pack that keeps the facts
needed to answer the query, including provenance headers.

```
input : [context-pack] + K chunks (kind, title, source, body)
target: <= N tokens, same provenance discipline
```

Protected content is out of scope on purpose. A skill is a procedure plus tool and
resource references; a paraphrased procedure -- or a renamed tool -- is a bug. ``ctxe distill`` therefore drops `fidelity=exact`
bodies from the target pack and keeps only their index cards, then verifies every
protected block survives byte-for-byte (`verify_preservation`). `--include-exact`
exists for experiments, not for production data.

This is a **compression** task, not a chat task. It is deliberately narrow: a
small model that only rewrites context packs is cheap to run, easy to evaluate,
and cannot hallucinate a new policy the way a general assistant can.

## Pipeline

```
engine.assemble(query) ──► full pack ──► teacher.compress() ──► target pack
                                              │
                                              ▼
                                    data/ctx-sft.jsonl
                                              │
                                     LoRA SFT (0.5B class)
                                              │
                                              ▼
                          TransformersStudent.compress(text, N)
```

### 1. Choose queries

`ctxe distill` uses explicit `--query` values, a `--queries-file`, or `auto_queries()`
which takes one query per memory/skill/doc/instruction chunk title. Auto queries
are a bootstrap, not a benchmark: they over-sample whatever happens to be indexed.

### 2. Choose a teacher

Default: `HeuristicStudent` — extractive, deterministic, no GPU.

To use a stronger teacher, implement the same protocol:

```python
class MyTeacher:
    name = "qwen-plus"
    def compress(self, text: str, max_tokens: int) -> str:
        return call_my_llm(text, max_tokens)
```

Keep the teacher's prompt identical to `dataset.SYSTEM_PROMPT`; the student learns
whatever the teacher does, including its mistakes.

### 3. Export

```bash
ctxe distill --queries-file examples/queries.txt --out data/ctx-sft.jsonl --target-tokens 320
```

Each row: standard `messages` (system/user/assistant) plus `meta` with chunk ids,
teacher name, source/target token counts. `meta.chunk_ids` makes every sample
traceable to the exact pack that produced it.

### 4. Train

```bash
pip install -e '.[train]'
ctxe train --dataset data/ctx-sft.jsonl --model Qwen/Qwen2.5-0.5B-Instruct \
  --out checkpoints/ctx-distiller --epochs 3 --lora-r 16
```

Implementation: LoRA (`q_proj`, `v_proj`), chat template applied by the tokenizer,
labels = input ids (prompt tokens are not masked). Fine for a baseline; mask the
prompt for a cleaner objective.

`--dry-run` needs no dependencies and prints rows, chars, model, LoRA config and
output path.

### 5. Serve the student

```bash
ctxe compress --query "预算如何控制" --max-tokens 300 \
  --model checkpoints/ctx-distiller --metrics
```

Any interface accepts `model=<path>`: CLI, `POST /v1/compress`,
`context_compress` over MCP.

## Evaluation

`context_engine.distill.evaluate` reports:

- `compression_ratio = out_tokens / in_tokens`
- `fact_recall = |facts(original) ∩ facts(compressed)| / |facts(original)|`

"Facts" are regex-extracted numbers, backticked identifiers and latin tokens.
This is a cheap proxy: it rewards keeping paths/numbers, ignores paraphrase
quality, and is sensitive to tokenization. Treat it as a regression guard, not a
leaderboard.

Suggested acceptance gate for a trained student:

| Metric | Gate |
|---|---|
| compression ratio | <= 0.35 at target 320 |
| fact recall | >= 0.60 |
| provenance header retention | 100% |
| protected block retention (`verify_preservation`) | 100% |
| over-budget rate | 0% |

The heuristic baseline in this repo reaches roughly 0.17–0.33 ratio and 0.20–0.43
recall on the demo corpus — enough to prove the plumbing, not enough to ship.

## Limitations

- No trained weights are included.
- The dataset is as good (and as biased) as the teacher and the query set.
- `TransformersStudent` is a thin, synchronous wrapper: no batching, no quantization,
  no KV cache reuse across calls.
- Distillation compresses *assembled packs*; it does not learn retrieval. A student
  cannot recover a fact the engine failed to retrieve.
