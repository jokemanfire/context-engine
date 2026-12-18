"""Run the benchmark: generate, index, ask, grade, and report.

Two properties make the numbers meaningful rather than decorative:

* **no memory, no answer** — the fact never appears in the question, and an
  engine over an empty corpus scores 0 by construction (checked in every run);
* **exact grading** — answers are unique literals, so "did the pack contain it"
  is a substring check, not a judge model's opinion.

Everything is offline and deterministic: same seed, same numbers.
"""

from __future__ import annotations

import statistics
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..config import EngineConfig, SourceSpec
from ..engine import ContextEngine
from .corpus import Record, Task, generate_corpus, generate_tasks, negative_tasks


@dataclass
class TaskResult:
    id: str
    question: str
    answer: str
    fact: str
    rank: int  # 1-based rank of the first hit containing the answer, 0 = miss
    pack_has_answer: bool
    pack_tokens: int
    latency_ms: float

    @property
    def reciprocal_rank(self) -> float:
        return 1.0 / self.rank if self.rank else 0.0

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class BenchReport:
    seed: int
    persona_size: int
    tasks: int
    chunks: int
    budget: int
    recall_at: dict[int, float] = field(default_factory=dict)
    mrr: float = 0.0
    pack_hit_rate: float = 0.0
    pack_tokens_median: int = 0
    latency_ms_median: float = 0.0
    negative_questions: int = 0
    discrimination_auc: float = 0.0
    negative_top1_median: float = 0.0
    positive_top1_median: float = 0.0
    empty_corpus_recall: float = 0.0
    by_fact: dict[str, float] = field(default_factory=dict)
    results: list[TaskResult] = field(default_factory=list)

    def summary(self) -> dict:
        data = asdict(self)
        data.pop("results")
        return data

    def to_markdown(self) -> str:
        lines = [
            "## context-engine benchmark",
            "",
            f"- corpus: {self.chunks} chunks, 3 personas × {self.persona_size} records (seed {self.seed})",
            f"- tasks: {self.tasks}, budget: {self.budget} tokens",
            "",
            "| metric | value |",
            "|---|---|",
        ]
        for k in sorted(self.recall_at):
            lines.append(f"| recall@{k} | {self.recall_at[k] * 100:.1f}% |")
        lines += [
            f"| MRR | {self.mrr:.3f} |",
            f"| answer in pack | {self.pack_hit_rate * 100:.1f}% |",
            f"| pack tokens (median) | {self.pack_tokens_median} |",
            f"| latency (median) | {self.latency_ms_median:.1f} ms |",
            f"| discrimination vs {self.negative_questions} unknown questions (AUC) | {self.discrimination_auc:.3f} |",
            f"| top-1 score, known / unknown (median) | {self.positive_top1_median} / {self.negative_top1_median} |",
            f"| recall with an empty corpus | {self.empty_corpus_recall * 100:.1f}% |",
        ]
        if self.by_fact:
            lines += ["", "| question type | recall@5 |", "|---|---|"]
            for fact, value in sorted(self.by_fact.items()):
                lines.append(f"| {fact} | {value * 100:.1f}% |")
        return "\n".join(lines) + "\n"


def _auc(positive: list[float], negative: list[float]) -> float:
    """Probability a known-question score exceeds an unknown-question score."""
    if not positive or not negative:
        return 0.0
    wins = 0.0
    for p in positive:
        for n in negative:
            wins += 1.0 if p > n else (0.5 if p == n else 0.0)
    return round(wins / (len(positive) * len(negative)), 3)


def _engine(root: Path, budget: int) -> ContextEngine:
    spec = SourceSpec(type="files", path=str(root), priority=0.6, options={"kind": "doc"})
    config = EngineConfig(budget_tokens=budget)
    engine = ContextEngine([spec], config)
    engine.index()
    return engine


def run_bench(
    workdir: str | Path | None = None,
    seed: int = 7,
    per_persona: int = 30,
    budget: int = 400,
    limit: int | None = None,
    ks: tuple[int, ...] = (1, 3, 5),
) -> BenchReport:
    """Generate the corpus, index it, run every task, return graded results."""
    tmp = None
    if workdir is None:
        tmp = tempfile.TemporaryDirectory()
        workdir = tmp.name
    root = Path(workdir)
    try:
        records: list[Record] = generate_corpus(root, seed=seed, per_persona=per_persona)
        tasks: list[Task] = generate_tasks(records, limit=limit)
        engine = _engine(root, budget)

        results: list[TaskResult] = []
        for task in tasks:
            started = time.perf_counter()
            hits = engine.search(task.question, limit=max(ks))
            latency = (time.perf_counter() - started) * 1000.0
            rank = 0
            source = task.source_path
            for index, hit in enumerate(hits, start=1):
                path = getattr(hit.chunk.provenance, "path", "") or ""
                if source and path == source:
                    rank = index
                    break
            bundle = engine.assemble(task.question, budget_tokens=budget)
            rendered = bundle.render()
            results.append(
                TaskResult(
                    id=task.id,
                    question=task.question,
                    answer=task.answer,
                    fact=task.fact,
                    rank=rank,
                    pack_has_answer=task.answer in rendered,
                    pack_tokens=bundle.used_tokens,
                    latency_ms=latency,
                )
            )

        report = BenchReport(
            seed=seed,
            persona_size=per_persona,
            tasks=len(tasks),
            chunks=len(engine.chunks),
            budget=budget,
            results=results,
        )
        for k in ks:
            report.recall_at[k] = (
                sum(1 for r in results if 0 < r.rank <= k) / len(results) if results else 0.0
            )
        report.mrr = statistics.mean(r.reciprocal_rank for r in results) if results else 0.0
        report.pack_hit_rate = (
            sum(1 for r in results if r.pack_has_answer) / len(results) if results else 0.0
        )
        report.pack_tokens_median = int(statistics.median([r.pack_tokens for r in results])) if results else 0
        report.latency_ms_median = (
            round(statistics.median([r.latency_ms for r in results]), 1) if results else 0.0
        )

        # false positives: questions the corpus cannot answer
        negatives = negative_tasks()
        negative_scores: list[float] = []
        for question in negatives:
            hits = engine.search(question, limit=1)
            negative_scores.append(hits[0].score if hits else 0.0)
        positive_scores = [engine.search(t.question, limit=1)[0].score for t in tasks]
        report.negative_questions = len(negatives)
        # A lexical engine always returns *something*, so "false positive rate at
        # a threshold" says more about the threshold than the engine. Report
        # discrimination instead: the chance a known question outranks an unknown
        # one (AUC 0.5 = indistinguishable, 1.0 = perfect separation).
        report.discrimination_auc = _auc(positive_scores, negative_scores)
        report.negative_top1_median = round(statistics.median(negative_scores), 3)
        report.positive_top1_median = round(statistics.median(positive_scores), 3)

        # the "fails without history" certificate
        with tempfile.TemporaryDirectory() as empty_dir:
            empty_engine = _engine(Path(empty_dir), budget)
            without = 0
            for task in tasks:
                hits = empty_engine.search(task.question, limit=max(ks))
                if any(getattr(h.chunk.provenance, "path", "") == task.source_path for h in hits):
                    without += 1
            report.empty_corpus_recall = without / len(tasks) if tasks else 0.0

        # recall by question type, so a regression is localisable
        by_fact: dict[str, list[int]] = {}
        for result in results:
            by_fact.setdefault(result.fact, []).append(1 if 0 < result.rank <= max(ks) else 0)
        report.by_fact = {fact: sum(values) / len(values) for fact, values in by_fact.items()}
        return report
    finally:
        if tmp is not None:
            tmp.cleanup()
