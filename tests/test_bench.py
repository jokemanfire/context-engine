"""The benchmark grades what it says it grades.

These tests do not assert a quality floor (a corpus change would make that a
flaky test); they assert the *measurement*: same seed same corpus, a known
answer is only credited when it comes from the right file, an empty corpus scores
zero, and the aggregation is arithmetically sound.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from context_engine.bench import run_bench
from context_engine.bench.corpus import generate_corpus, generate_tasks, negative_tasks
from context_engine.bench.runner import _auc


class CorpusTest(unittest.TestCase):
    def test_same_seed_same_corpus(self) -> None:
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            left = generate_corpus(Path(a) / "c", seed=11, per_persona=5)
            right = generate_corpus(Path(b) / "c", seed=11, per_persona=5)
            self.assertEqual([r.text for r in left], [r.text for r in right])
            self.assertEqual([r.id for r in left], [r.id for r in right])

    def test_different_seed_differs(self) -> None:
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            left = generate_corpus(Path(a) / "c", seed=1, per_persona=5)
            right = generate_corpus(Path(b) / "c", seed=2, per_persona=5)
            self.assertNotEqual([r.text for r in left], [r.text for r in right])

    def test_question_never_leaks_its_answer(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            records = generate_corpus(Path(d) / "c", seed=3, per_persona=8)
            for task in generate_tasks(records):
                self.assertNotIn(task.answer, task.question, msg=task.question)

    def test_every_task_points_at_a_real_file(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            records = generate_corpus(Path(d) / "c", seed=3, per_persona=8)
            for task in generate_tasks(records):
                self.assertTrue(Path(task.source_path).is_file(), task.source_path)

    def test_negative_questions_are_answered_by_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            records = generate_corpus(Path(d) / "c", seed=5, per_persona=6)
            corpus = "\n".join(r.text for r in records)
            for question in negative_tasks(5):
                self.assertNotIn(question[:6], corpus)


class BenchTest(unittest.TestCase):
    def test_report_is_well_formed(self) -> None:
        report = run_bench(seed=7, per_persona=10, budget=300)
        self.assertGreater(report.tasks, 0)
        self.assertGreater(report.chunks, 0)
        self.assertEqual(report.budget, 300)
        for k in (1, 3, 5):
            self.assertIn(k, report.recall_at)
            self.assertGreaterEqual(report.recall_at[k], 0.0)
            self.assertLessEqual(report.recall_at[k], 1.0)
        # nested recall: a hit at rank 1 is also a hit at rank 5
        self.assertLessEqual(report.recall_at[1], report.recall_at[5])
        self.assertGreater(report.pack_tokens_median, 0)
        self.assertLessEqual(report.pack_tokens_median, 300)
        self.assertIn("context-engine benchmark", report.to_markdown())

    def test_empty_corpus_scores_zero(self) -> None:
        report = run_bench(seed=7, per_persona=6, budget=300)
        self.assertEqual(report.empty_corpus_recall, 0.0)

    def test_same_seed_same_numbers(self) -> None:
        first = run_bench(seed=21, per_persona=8, budget=300)
        second = run_bench(seed=21, per_persona=8, budget=300)
        self.assertEqual(first.recall_at, second.recall_at)
        self.assertEqual(first.tasks, second.tasks)

    def test_auc_bounds(self) -> None:
        self.assertEqual(_auc([0.9, 0.8], [0.1, 0.2]), 1.0)
        self.assertEqual(_auc([0.1], [0.9]), 0.0)
        self.assertEqual(_auc([], [0.5]), 0.0)


if __name__ == "__main__":
    unittest.main()
