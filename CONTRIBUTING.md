# Contributing

## Ground rules

1. **One abstraction.** New context types map onto an existing `Kind` unless they
   play a genuinely new role in the prompt. Explain the role in the PR.
2. **No logic in interfaces.** CLI / HTTP / MCP only translate parameters. If a
   behavior differs per interface, it belongs in `EngineConfig`.
3. **Budget is a hard invariant.** Any change to assembly must keep
   `used_tokens <= budget_tokens` and report dropped chunks with a reason.
4. **Provenance is mandatory.** A chunk without a source path is a bug.

## Development

```bash
python -m pip install -e .
make test          # PYTHONPATH=src python -m unittest discover -s tests -v
make demo          # assemble + compress the demo corpus
```

No network and no third-party runtime dependencies are needed for the core or the
test suite. Training extras (`.[train]`) are optional.

## Adding a source adapter

1. Create `src/context_engine/sources/<name>.py` subclassing `Source`.
2. Emit `ContextChunk` with `kind`, `scope`, `priority`, `provenance`, `updated_at`.
3. Register it in `SOURCE_TYPES`.
4. Add a unit test with a temporary directory; do not depend on the demo corpus.
5. Document the chunking rule in `docs/ARCHITECTURE.md`.

## Adding an interface

Call `engine.search()` / `engine.assemble()` / `student.compress()`. Do not
re-implement ranking, dedupe or budgeting. Add an end-to-end test that asserts the
budget invariant, not just a 200 response.

## Pull requests

- One concern per PR; include the test that would fail without the change.
- State what you ran (`make test`, demo command) and the observed output.
- For distillation changes, include compression ratio and fact recall before/after.
