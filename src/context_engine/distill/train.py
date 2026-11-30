"""LoRA SFT for a small context-distillation model.

Heavy dependencies are optional and imported only when actually training:

    pip install -e '.[train]'
    ctxe distill --out data/ctx-sft.jsonl
    ctxe train --dataset data/ctx-sft.jsonl --model Qwen/Qwen2.5-0.5B-Instruct \
        --out checkpoints/ctx-distiller --dry-run   # prints the plan, no GPU

Then serve it through the same interface:

    ctxe compress --file pack.txt --model checkpoints/ctx-distiller
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def build_plan(dataset: str, model: str, out: str, epochs: float, lr: float,
               max_seq_len: int, lora_r: int, batch_size: int) -> dict:
    rows = 0
    tokens = 0
    path = Path(dataset).expanduser()
    if path.is_file():
        with path.open(encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                rows += 1
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                for message in record.get("messages", []):
                    tokens += len(message.get("content", ""))
    return {
        "task": "context-compression (SFT)",
        "dataset": str(path),
        "rows": rows,
        "chars": tokens,
        "base_model": model,
        "output_dir": out,
        "epochs": epochs,
        "learning_rate": lr,
        "max_seq_len": max_seq_len,
        "lora": {"r": lora_r, "alpha": lora_r * 2, "dropout": 0.05, "target_modules": ["q_proj", "v_proj"]},
        "batch_size": batch_size,
        "note": "requires pip install -e '.[train]' (torch, transformers, peft, datasets)",
    }


def train(args: argparse.Namespace) -> dict:
    plan = build_plan(
        args.dataset, args.model, args.out, args.epochs, args.lr,
        args.max_seq_len, args.lora_r, args.batch_size,
    )
    if args.dry_run:
        return plan

    try:
        import torch
        from datasets import load_dataset
        from peft import LoraConfig, get_peft_model
        from transformers import (
            AutoModelForCausalLM,
            AutoTokenizer,
            DataCollatorForLanguageModeling,
            Trainer,
            TrainingArguments,
        )
    except ImportError as exc:  # pragma: no cover - optional deps
        raise RuntimeError("training needs `pip install -e '.[train]'`; use --dry-run to inspect the plan") from exc

    out = Path(args.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)

    tokenizer = AutoTokenizer.from_pretrained(args.model)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    dataset = load_dataset("json", data_files=str(Path(args.dataset).expanduser()), split="train")

    def encode(example):
        text = tokenizer.apply_chat_template(example["messages"], tokenize=False)
        ids = tokenizer(text, truncation=True, max_length=args.max_seq_len)
        ids["labels"] = list(ids["input_ids"])
        return ids

    dataset = dataset.map(encode, remove_columns=dataset.column_names)

    model = AutoModelForCausalLM.from_pretrained(
        args.model,
        torch_dtype=torch.float32 if args.cpu else "auto",
        device_map=None if args.cpu else "auto",
    )
    lora = LoraConfig(
        r=args.lora_r,
        lora_alpha=args.lora_r * 2,
        lora_dropout=0.05,
        bias="none",
        task_type="CAUSAL_LM",
        target_modules=["q_proj", "v_proj"],
    )
    model = get_peft_model(model, lora)

    training_args = TrainingArguments(
        output_dir=str(out),
        num_train_epochs=args.epochs,
        learning_rate=args.lr,
        per_device_train_batch_size=args.batch_size,
        gradient_accumulation_steps=args.grad_accum,
        logging_steps=10,
        save_strategy="epoch",
        report_to=[],
        remove_unused_columns=False,
    )
    trainer = Trainer(
        model=model,
        args=training_args,
        train_dataset=dataset,
        data_collator=DataCollatorForLanguageModeling(tokenizer=tokenizer, mlm=False),
    )
    trainer.train()
    model.save_pretrained(out)
    tokenizer.save_pretrained(out)

    report = {**plan, "status": "trained", "output_dir": str(out)}
    (out / "train_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ctxe train", description="LoRA SFT for a context distillation model")
    parser.add_argument("--dataset", required=True, help="jsonl produced by `ctxe distill`")
    parser.add_argument("--model", default="Qwen/Qwen2.5-0.5B-Instruct")
    parser.add_argument("--out", default="checkpoints/ctx-distiller")
    parser.add_argument("--epochs", type=float, default=3.0)
    parser.add_argument("--lr", type=float, default=2e-4)
    parser.add_argument("--max-seq-len", type=int, default=2048)
    parser.add_argument("--lora-r", type=int, default=16)
    parser.add_argument("--batch-size", type=int, default=1)
    parser.add_argument("--grad-accum", type=int, default=8)
    parser.add_argument("--cpu", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        report = train(args)
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
