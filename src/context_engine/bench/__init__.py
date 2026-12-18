"""Offline, deterministic benchmark for retrieval + assembly quality."""

from .corpus import Record, Task, generate_corpus, generate_tasks, negative_tasks
from .runner import BenchReport, TaskResult, run_bench

__all__ = [
    "BenchReport",
    "Record",
    "Task",
    "TaskResult",
    "generate_corpus",
    "generate_tasks",
    "negative_tasks",
    "run_bench",
]
