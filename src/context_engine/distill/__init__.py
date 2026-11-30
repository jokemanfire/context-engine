"""Distillation: context packs -> SFT data -> a small context model."""

from .compress import HeuristicStudent, StudentContextModel, load_student
from .dataset import build_records, write_jsonl
from .evaluate import evaluate_compression

__all__ = [
    "HeuristicStudent",
    "StudentContextModel",
    "load_student",
    "build_records",
    "write_jsonl",
    "evaluate_compression",
]
