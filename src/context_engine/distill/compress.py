"""Context compression: the inference side of the distilled context model.

A "context small model" is any object implementing ``compress(text, max_tokens)``.
``HeuristicStudent`` is the dependency-free baseline and the teacher fallback;
``TransformersStudent`` loads a distilled checkpoint (LoRA merged or full) and
is the target runtime for ``ctxe train``.

Fidelity contract:

- ``!exact`` sections (skills, rules, facts) and fenced code blocks are kept
  byte-for-byte, never sentence-split or paraphrased.
- Skills are atomic: a header plus all of its lines either survives together or
  the compressor raises ``ProtectionError`` (or returns the original text when
  ``allow_overflow=True``). There is no "compress the skill a bit" mode.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from ..errors import ProtectionError
from ..tokenizer import count_tokens

# CJK/full-width punctuation, or a period followed by whitespace/end, so
# "0.5B" and "a.b" stay intact.
_SENTENCE = re.compile(r""".+?(?:[。！？!?]+|\.(?=[\s"')\]]|$)|$)""", re.S)
_HEADER = re.compile(r"^--- \[([a-z]+)\] (.*?) @ (.*?)( !exact)?$")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*%?")
_IDENT = re.compile(r"`[^`]+`|[A-Za-z][A-Za-z0-9_.+-]{2,}")
_WORD = re.compile(r"[A-Za-z0-9_]{2,}")
_CJK_CHAR = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
_FENCE = "```"


def _cost(text: str) -> int:
    return count_tokens(text) + 1


@dataclass
class Seg:
    text: str
    order: int
    group: int
    header: bool = False
    protected: bool = False


@runtime_checkable
class StudentContextModel(Protocol):
    name: str

    def compress(self, text: str, max_tokens: int) -> str:  # pragma: no cover - protocol
        ...


def _segments(text: str) -> list[Seg]:
    segs: list[Seg] = []
    order = 0
    group = -1
    exact = False
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            if exact:
                segs.append(Seg(line, order, group, protected=True))
                order += 1
            i += 1
            continue
        if line.startswith("[context-pack]"):
            segs.append(Seg(line.rstrip(), order, -1, header=True, protected=True))
            order += 1
            i += 1
            continue
        match = _HEADER.match(line.rstrip())
        if match:
            group = order
            exact = bool(match.group(4))
            segs.append(Seg(line.rstrip(), order, group, header=True))
            order += 1
            i += 1
            continue
        if line.strip().startswith(_FENCE) and not exact:
            block = [line]
            i += 1
            while i < len(lines):
                block.append(lines[i])
                if lines[i].strip().startswith(_FENCE):
                    i += 1
                    break
                i += 1
            segs.append(Seg("\n".join(block), order, group, protected=True))
            order += 1
            continue
        if exact:
            segs.append(Seg(line, order, group, protected=True))
            order += 1
            i += 1
            continue
        for match in _SENTENCE.finditer(line):
            piece = match.group(0).strip()
            if piece:
                segs.append(Seg(piece, order, group))
                order += 1
        i += 1
    return segs


class HeuristicStudent:
    """Extractive baseline with a hard protection contract.

    Header cost is budgeted separately (at most ~70% of the target) so a pack
    with many chunks cannot starve the actual content.
    """

    name = "heuristic-extractive"

    def __init__(self, allow_overflow: bool = False):
        self.allow_overflow = allow_overflow

    def _score(self, body: list[Seg]) -> list[tuple[float, int]]:
        docs = [_WORD.findall(s.text.lower()) + _CJK_CHAR.findall(s.text) for s in body]
        df: Counter[str] = Counter()
        for doc in docs:
            df.update(set(doc))
        n = len(body) or 1
        scored: list[tuple[float, int]] = []
        for idx, seg in enumerate(body):
            words = docs[idx]
            idf = sum(math.log(1 + n / (1 + df[w])) for w in set(words)) / math.sqrt(len(words)) if words else 0.0
            bonus = 0.0
            if _NUMBER.search(seg.text):
                bonus += 1.2
            if _IDENT.search(seg.text):
                bonus += 0.8
            if re.search(r"[A-Z]{2,}", seg.text):
                bonus += 0.4
            if seg.text.startswith(("-", "*", "|")):
                bonus += 0.3
            scored.append((idf + bonus, idx))
        scored.sort(reverse=True)
        return scored

    def compress(self, text: str, max_tokens: int) -> str:
        segs = _segments(text)
        if not segs:
            return ""
        header_of = {s.group: s for s in segs if s.header and s.group >= 0}
        protected = [s for s in segs if s.protected]
        protected_groups = {s.group for s in protected if s.group >= 0}
        protected_cost = sum(_cost(s.text) for s in protected) + sum(
            _cost(header_of[g].text) for g in protected_groups if g in header_of
        )

        if protected_cost > max_tokens:
            if self.allow_overflow:
                return text.strip()
            raise ProtectionError(
                f"protected context (skills/rules/code) needs {protected_cost} tokens, "
                f"budget is {max_tokens}; raise the budget or pass allow_overflow"
            )

        candidates = [s for s in segs if not s.header and not s.protected and s.group not in protected_groups]
        if not candidates:
            return "\n".join(s.text for s in segs)

        scored = self._score(candidates)
        best_by_group: dict[int, float] = {}
        for score, idx in scored:
            group = candidates[idx].group
            best_by_group[group] = max(best_by_group.get(group, -1.0), score)

        header_budget = max(0, int(max_tokens * 0.70) - protected_cost)
        allowed: set[int] = set()
        extra_headers = 0
        for group, _ in sorted(best_by_group.items(), key=lambda kv: kv[1], reverse=True):
            header = header_of.get(group)
            if header is None:
                allowed.add(group)
                continue
            cost = _cost(header.text)
            if extra_headers + cost <= header_budget:
                allowed.add(group)
                extra_headers += cost

        remaining = max(0, max_tokens - protected_cost - extra_headers)
        chosen: set[int] = set()
        used_body = 0
        for _, idx in scored:
            seg = candidates[idx]
            if seg.group not in allowed:
                continue
            cost = _cost(seg.text)
            if used_body + cost > remaining:
                continue
            chosen.add(seg.order)
            used_body += cost
            if used_body >= remaining * 0.98:
                break

        selected_groups = {s.group for s in candidates if s.order in chosen}
        # Every allowed header should earn its keep: give it one sentence if room.
        for group in sorted(allowed - selected_groups):
            for _, idx in scored:
                seg = candidates[idx]
                if seg.group != group or seg.order in chosen:
                    continue
                cost = _cost(seg.text)
                if used_body + cost <= remaining:
                    chosen.add(seg.order)
                    used_body += cost
                    selected_groups.add(group)
                break

        lines: list[str] = []
        for seg in segs:
            if seg.header:
                if seg.text.startswith("[context-pack]") or seg.group in protected_groups or seg.group in selected_groups:
                    lines.append(seg.text)
            elif seg.protected:
                lines.append(seg.text)
            elif seg.order in chosen:
                lines.append(seg.text)
        return "\n".join(lines)


class TransformersStudent:
    """Runtime wrapper for a small model distilled by ``ctxe train``.

    The prompt restates the fidelity contract; the guard in ``compress`` is
    still the authority, because prompts are not guarantees.
    """

    def __init__(self, model_path: str, max_input_tokens: int = 4096, allow_overflow: bool = False):
        try:
            import torch
            from transformers import AutoModelForCausalLM, AutoTokenizer
        except ImportError as exc:  # pragma: no cover - optional deps
            raise RuntimeError("TransformersStudent requires `pip install -e .[train]`") from exc
        self._torch = torch
        self.name = model_path
        self.allow_overflow = allow_overflow
        self.tokenizer = AutoTokenizer.from_pretrained(model_path)
        self.model = AutoModelForCausalLM.from_pretrained(model_path)
        self.model.eval()
        self.max_input_tokens = max_input_tokens

    def compress(self, text: str, max_tokens: int) -> str:  # pragma: no cover - needs weights
        prompt = (
            "You are a context distiller. Compress the CONTEXT PACK below to at most "
            f"{max_tokens} tokens. Sections marked `!exact` and fenced code blocks must "
            "be copied byte-for-byte and never paraphrased, reordered or truncated. "
            "Drop whole `!exact` sections only if they cannot fit, and never emit a "
            "partial one. Output only the compressed pack.\n\n" + text
        )
        ids = self.tokenizer(prompt, return_tensors="pt", truncation=True, max_length=self.max_input_tokens)
        with self._torch.no_grad():
            out = self.model.generate(**ids, max_new_tokens=max_tokens, do_sample=False)
        generated = out[0][ids["input_ids"].shape[1] :]
        result = self.tokenizer.decode(generated, skip_special_tokens=True).strip()

        from .integrity import verify_preservation

        report = verify_preservation(text, result)
        if not report["ok"]:
            if self.allow_overflow:
                return text.strip()
            raise ProtectionError(
                "distilled model dropped protected content: "
                f"{report['missing_blocks']} block(s), {report['missing_fences']} code fence(s)"
            )
        return result


def load_student(spec: str = "heuristic", allow_overflow: bool = False) -> StudentContextModel:
    if spec in ("heuristic", "extractive", "baseline"):
        return HeuristicStudent(allow_overflow=allow_overflow)
    return TransformersStudent(spec, allow_overflow=allow_overflow)
