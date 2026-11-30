# Design notes

## Why one engine
Memory, skills and session transcripts share one substrate: text. They differ in
lifecycle and governance, so that difference belongs in metadata (kind, scope,
priority), not in three separate retrieval subsystems.

## Interfaces
CLI, HTTP and MCP are thin adapters over the same engine. No behavior is
implemented twice, so every interface sees the same ranking and budget rules.

## Distillation
A context pack is itself training data: the full pack is the input, a compressed
pack is the target. A small model trained on that pair becomes the runtime
compressor and can run on-device.
