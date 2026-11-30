PY ?= python3
export PYTHONPATH := src

.PHONY: test demo distill train-dry serve clean
test:
	$(PY) -m unittest discover -s tests -v

demo:
	$(PY) -m context_engine.interfaces.cli -c examples/context-engine.toml selftest "上下文引擎如何控制预算"

distill:
	$(PY) -m context_engine.interfaces.cli -c examples/context-engine.toml distill \
		--queries-file examples/queries.txt --out data/ctx-sft.jsonl

train-dry:
	$(PY) -m context_engine.interfaces.cli train --dataset data/ctx-sft.jsonl --dry-run

serve:
	$(PY) -m context_engine.interfaces.cli -c examples/context-engine.toml serve --port 8787
