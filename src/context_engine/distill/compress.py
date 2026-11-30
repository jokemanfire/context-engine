"""Context compression: the inference side of the distilled context model.

A "context small model" is any object implementing ``compress(text, max_tokens)``.
``HeuristicStudent`` is the dependency-free baseline and the teacher fallback;
``TransformersStudent`` loads a distilled checkpoint (LoRA merged or full) and
is the target runtime for ``ctxe train``.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Protocol, runtime_checkable

from ..tokenizer import count_tokens

# Sentence boundary: CJK/full-width punctuation, or a period followed by
# whitespace/end (so "0.5B" and "a.b" stay intact).
_SENTENCE = re.compile(r""".+?(?:[。！？!?]+|\.(?=[\s"')\]]|$)|$)""", re.S)
_STRUCT = re.compile(r"^(\[context-pack\]|--- \[)")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*%?")
_IDENT = re.compile(r"`[^`]+`|[A-Za-z][A-Za-z0-9_.+-]{2,}")
_WORD = re.compile(r"[A-Za-z0-9_]{2,}")
_CJK_CHAR = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")


@runtime_checkable
class StudentContextModel(Protocol):
    name: str

    def compress(self, text: str, max_tokens: int) -> str:  # pragma: no cover - protocol
        ...


def _segments(text: str) -> list[tuple[bool, str, int, int]]:
    """(is_structural, text, order, group) -- group is the owning chunk header."""
    out: list[tuple[bool, str, int, int]] = []
    order = 0
    group = -1
    for line in text.splitlines():
        if not line.strip():
            continue
        if _STRUCT.match(line):
            group = order
            out.append((True, line.rstrip(), order, group))
            order += 1
            continue
        for match in _SENTENCE.finditer(line):
            piece = match.group(0).strip()
            if piece:
                out.append((False, piece, order, group))
                order += 1
    return out


class HeuristicStudent:
    """Extractive baseline: keep rare, numeric and identifier-bearing sentences.

    Header cost is budgeted separately (at most ~55% of the target) so a pack
    with many chunks cannot starve the actual content.
    """

    name = "heuristic-extractive"

    def _score(self, body: list[tuple[bool, str, int, int]]) -> list[tuple[float, int]]:
        docs = [_WORD.findall(s[1].lower()) + _CJK_CHAR.findall(s[1]) for s in body]
        df: Counter[str] = Counter()
        for doc in docs:
            df.update(set(doc))
        n = len(body) or 1
        scored: list[tuple[float, int]] = []
        for idx, (_, sentence, _, _) in enumerate(body):
            words = docs[idx]
            idf = sum(math.log(1 + n / (1 + df[w])) for w in set(words)) / math.sqrt(len(words)) if words else 0.0
            bonus = 0.0
            if _NUMBER.search(sentence):
                bonus += 1.2
            if _IDENT.search(sentence):
                bonus += 0.8
            if re.search(r"[A-Z]{2,}", sentence):
                bonus += 0.4
            if sentence.startswith(("-", "*", "|")):
                bonus += 0.3
            scored.append((idf + bonus, idx))
        scored.sort(reverse=True)
        return scored

    def compress(self, text: str, max_tokens: int) -> str:
        segments = _segments(text)
        if not segments:
            return ""
        structural = [s for s in segments if s[0]]
        body = [s for s in segments if not s[0]]
        costs = {s[3]: count_tokens(s[1]) + 1 for s in structural}
        pack = next((s for s in structural if s[1].startswith("[context-pack]")), None)
        base = costs.get(pack[3], 0) if pack else 0

        if sum(costs.values()) > max_tokens:
            # Provenance alone exceeds the budget: keep headers that fit and be
            # explicit about what was dropped.
            kept: list[str] = []
            used = 0
            omitted = 0
            ordered = ([pack] if pack else []) + [s for s in structural if s is not pack]
            for item in ordered:
                cost = count_tokens(item[1]) + 1
                if used + cost <= max_tokens:
                    kept.append(item[1])
                    used += cost
                else:
                    omitted += 1
            if omitted:
                kept.append(f"[+{omitted} chunks omitted: budget]")
            return "\n".join(kept)

        if not body:
            return "\n".join(s[1] for s in structural)

        scored = self._score(body)
        best_by_group: dict[int, float] = {}
        for score, idx in scored:
            group = body[idx][3]
            best_by_group[group] = max(best_by_group.get(group, -1.0), score)

        header_budget = max(base, int(max_tokens * 0.55))
        allowed: set[int] = set()
        used_headers = base
        for group, _ in sorted(best_by_group.items(), key=lambda kv: kv[1], reverse=True):
            cost = costs.get(group, 0)
            if used_headers + cost > header_budget and allowed:
                continue
            allowed.add(group)
            used_headers += cost

        remaining = max(0, max_tokens - used_headers)
        chosen: set[int] = set()  # global segment order values
        used_body = 0
        for _, idx in scored:
            if body[idx][3] not in allowed:
                continue
            cost = count_tokens(body[idx][1]) + 1
            if used_body + cost > remaining:
                continue
            chosen.add(body[idx][2])
            used_body += cost
            if used_body >= remaining * 0.98:
                break

        groups_with_body = {body[idx][3] for idx in range(len(body)) if body[idx][2] in chosen}
        # Every allowed header should earn its keep: give it one sentence if room.
        for group in sorted(allowed - groups_with_body):
            for _, idx in scored:
                if body[idx][3] != group or body[idx][2] in chosen:
                    continue
                cost = count_tokens(body[idx][1]) + 1
                if used_body + cost <= remaining:
                    chosen.add(body[idx][2])
                    used_body += cost
                    groups_with_body.add(group)
                break
        groups_with_body = {body[idx][3] for idx in range(len(body)) if body[idx][2] in chosen}

        lines: list[str] = []
        for struct, piece, order, group in segments:
            if struct:
                if group in groups_with_body or (pack is not None and group == pack[3]):
                    lines.append(piece)
            elif order in chosen and group in groups_with_body:
                lines.append(piece)
        return "\n".join(lines)


class TransformersStudent:
    """Runtime wrapper for a small model distilled by ``ctxe train``."""

    def __init__(self, model_path: str, max_input_tokens: int = 4096):
        try:
            import torch
            from transformers import AutoModelForCausalLM, AutoTokenizer
        except ImportError as exc:  # pragma: no cover - optional deps
            raise RuntimeError("TransformersStudent requires `pip install -e .[train]`") from exc
        self._torch = torch
        self.name = model_path
        self.tokenizer = AutoTokenizer.from_pretrained(model_path)
        self.model = AutoModelForCausalLM.from_pretrained(model_path)
        self.model.eval()
        self.max_input_tokens = max_input_tokens

    def compress(self, text: str, max_tokens: int) -> str:  # pragma: no cover - needs weights
        prompt = (
            "You are a context distiller. Compress the CONTEXT PACK below to at most "
            f"{max_tokens} tokens. Keep provenance headers, decisions, numbers, file "
            "paths and constraints. Drop redundancy. Output only the compressed pack.\n\n" + text
        )
        ids = self.tokenizer(prompt, return_tensors="pt", truncation=True, max_length=self.max_input_tokens)
        with self._torch.no_grad():
            out = self.model.generate(**ids, max_new_tokens=max_tokens, do_sample=False)
        generated = out[0][ids["input_ids"].shape[1] :]
        return self.tokenizer.decode(generated, skip_special_tokens=True).strip()


def load_student(spec: str = "heuristic") -> StudentContextModel:
    if spec in ("heuristic", "extractive", "baseline"):
        return HeuristicStudent()
    return TransformersStudent(spec)
