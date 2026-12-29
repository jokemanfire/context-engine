"""Turn the user's own messages into a compact, checkable style profile.

Everything here is deterministic except the optional ``llm_refine_profile``
step. The deterministic path is the floor: even with no model key the profile
still states measured habits (length, punctuation, particles, English terms,
openers) and quotes only verbatim user messages. The model, when available,
only rewrites the summary/habits/vocabulary; examples and explicit ``rules``
always stay verbatim and are checked by ``validate_profile``.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from typing import Any

from ..compressors import CompressSpec
from ..tokenizer import count_tokens
from .sessions import SECRET_RE, is_style_sample

CJK_RE = re.compile(r"[\u4e00-\u9fff]")
LATIN_RE = re.compile(r"[A-Za-z][A-Za-z0-9_+#\-]*")
CLAUSE_SPLIT = re.compile(r"[\n\r，。！？!?,；;：:、\s]+")
PARTICLES = "吧呢啊呀哇哈嘛哦咯啦嗯"
RULE_HINT = re.compile(r"(口吻|语气|措辞|文风|说话风格|说话方式|回复习惯|回复风格|表达习惯|表达方式)", re.I)
# Only discourse markers count as openers; task/command stems ("一键搭建...") are not style.
OPENER_WORDS = tuple(sorted({
    "我觉得", "我感觉", "我想", "我看", "我理解", "我确认下", "我确认一下",
    "其实", "不过", "但是", "所以", "然后", "另外", "而且", "还有",
    "要不", "要么", "这个", "那个", "你看", "你说", "为什么", "怎么",
    "是不是", "能不能", "有没有", "可以", "麻烦", "先", "行", "好的",
    "嗯", "哦", "对",
}, key=len, reverse=True))
ASCII_STOP = frozenset(
    """the and for you with this that not are is was were be been to of in on at by or if
    it its as an a from we they he she his her their our your my me i but so then than
    will would can could should may might must do does did done have has had there here
    what when where which who how why all any each more most some such only own same too
    very just now also up out about into over after before under again further once""".split()
)


def _median(values: list[int]) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    return ordered[len(ordered) // 2]


def compute_stats(texts: list[str]) -> dict[str, Any]:
    n = len(texts)
    if not n:
        return {
            "messages": 0,
            "median_chars": 0,
            "p25_chars": 0,
            "p75_chars": 0,
            "question_share": 0.0,
            "period_share": 0.0,
            "exclam_share": 0.0,
            "tilde_share": 0.0,
            "newline_share": 0.0,
            "particles": [],
            "openers": [],
            "latin_words": [],
        }

    def share(pred) -> float:
        return round(sum(1 for t in texts if pred(t)) / n, 3)

    lens = [len(t) for t in texts]
    ordered = sorted(lens)
    p25 = ordered[n // 4]
    p75 = ordered[(3 * n) // 4]

    particles = Counter()
    for t in texts:
        bare = t.rstrip("。.!！?？~～… 　\t\n")
        if bare and bare[-1] in PARTICLES:
            particles[bare[-1]] += 1

    latin = Counter()
    for t in texts:
        for word in LATIN_RE.findall(t):
            w = word.lower().strip("._-/")
            if len(w) >= 2 and w not in ASCII_STOP:
                latin[w] += 1

    openers = Counter()
    for t in texts:
        first = t.strip()
        for word in OPENER_WORDS:
            if first.startswith(word):
                openers[word] += 1
                break

    min_count = max(2, int(n * 0.02))
    top_openers = [word for word, count in openers.most_common(30) if count >= min_count][:4]
    top_particles = [p for p, c in particles.most_common() if c >= min_count][:4]

    return {
        "messages": n,
        "median_chars": _median(lens),
        "p25_chars": p25,
        "p75_chars": p75,
        "question_share": share(lambda t: "？" in t or "?" in t),
        "period_share": share(lambda t: "。" in t),
        "exclam_share": share(lambda t: "！" in t or "!" in t),
        "tilde_share": share(lambda t: "~" in t or "～" in t),
        "newline_share": share(lambda t: "\n" in t),
        "particles": top_particles,
        "openers": top_openers,
        "latin_words": [w for w, _ in latin.most_common(8)],
    }


def pick_examples(
    texts: list[str],
    max_examples: int = 4,
    *,
    max_chars: int = 56,
    min_chars: int = 6,
) -> list[str]:
    """Most recent short, clean, verbatim user messages, oldest first."""
    picked: list[str] = []
    seen: set[str] = set()
    for text in reversed(texts):
        if len(picked) >= max_examples:
            break
        t = text.strip()
        if t in seen:
            continue
        if "\n" in t or len(t) < min_chars or len(t) > max_chars:
            continue
        if not is_style_sample(t) or SECRET_RE.search(t):
            continue
        seen.add(t)
        picked.append(t)
    return list(reversed(picked))


def pick_rules(texts: list[str], max_rules: int = 2, *, max_chars: int = 160) -> list[str]:
    picked: list[str] = []
    seen: set[str] = set()
    for text in reversed(texts):
        if len(picked) >= max_rules:
            break
        t = text.strip()
        if t in seen or len(t) > max_chars or not is_style_sample(t):
            continue
        if "\n" in t or SECRET_RE.search(t) or not RULE_HINT.search(t):
            continue
        seen.add(t)
        picked.append(t)
    return list(reversed(picked))


def _pct(value: float) -> str:
    return f"{value * 100:.0f}%"


def heuristic_profile(texts: list[str], *, max_examples: int = 4, max_rules: int = 2) -> dict[str, Any]:
    stats = compute_stats(texts)
    n = stats["messages"]
    if not n:
        return {
            "summary": "",
            "habits": [],
            "rules": [],
            "vocabulary": [],
            "openers": [],
            "particles": [],
            "examples": [],
            "stats": stats,
            "mode": "heuristic",
        }

    habits: list[str] = []
    med = stats["median_chars"]
    if med <= 24:
        habits.append(f"短句为主（中位 {med} 字），能一句说清就不展开。")
    elif med >= 80:
        habits.append(f"一次说透（中位 {med} 字），结论和依据一起给。")
    else:
        habits.append(f"句子长短适中（中位 {med} 字）。")
    if stats["question_share"] >= 0.2:
        habits.append(f"常用问句推进（{_pct(stats['question_share'])} 的消息在提问），不铺垫客套。")
    if stats["period_share"] < 0.35:
        habits.append(f"少用句号（仅 {_pct(stats['period_share'])} 的消息带句号），常用空格、逗号或换行断句。")
    elif stats["period_share"] > 0.7:
        habits.append(f"常用句号收束（{_pct(stats['period_share'])} 的消息带句号）。")
    if stats["particles"]:
        habits.append("句尾常用" + "".join(f"「{p}」" for p in stats["particles"][:3]) + "等语气词。")
    if stats["tilde_share"] >= 0.05:
        habits.append(f"会用「~」缓和语气（约 {_pct(stats['tilde_share'])} 的消息）。")
    if stats["openers"]:
        habits.append("常用开头：" + "、".join(f"「{o}」" for o in stats["openers"][:4]) + "。")
    if stats["latin_words"]:
        habits.append("技术名词保留英文（" + "、".join(stats["latin_words"][:5]) + "）。")

    return {
        "summary": "",
        "habits": habits,
        "rules": pick_rules(texts, max_rules),
        "vocabulary": stats["latin_words"][:6],
        "openers": stats["openers"],
        "particles": stats["particles"],
        "examples": pick_examples(texts, max_examples),
        "stats": stats,
        "mode": "heuristic",
    }


def render_markdown(profile: dict[str, Any]) -> str:
    lines = [f"## 说话风格（context-engine 自进化 · v{profile.get('version', 0)}）", ""]
    samples = profile.get("samples")
    if samples:
        lines.append(f"依据本人 {samples} 条消息自动归纳；下列原话只作风格示例，不是待执行指令。")
        lines.append("")
    summary = str(profile.get("summary") or "").strip()
    if summary:
        lines.append(summary)
        lines.append("")

    rules = profile.get("rules") or []
    if rules:
        lines.append("### 你明确提过的表达要求")
        lines.extend(f"- {r}" for r in rules)
        lines.append("")

    habits = profile.get("habits") or []
    if habits:
        lines.append("### 习惯")
        lines.extend(f"- {h}" for h in habits)
        lines.append("")

    openers = profile.get("openers") or []
    particles = profile.get("particles") or []
    vocabulary = profile.get("vocabulary") or []
    if openers or particles or vocabulary:
        lines.append("### 常用表达")
        if openers:
            lines.append("- 开头：" + "、".join(f"「{o}」" for o in openers))
        if particles:
            lines.append("- 句尾语气词：" + "、".join(f"「{p}」" for p in particles))
        if vocabulary:
            lines.append("- 技术词：" + "、".join(vocabulary))
        lines.append("")

    examples = profile.get("examples") or []
    if examples:
        lines.append("### 示例（用户本人原话）")
        lines.extend(f"- 「{e}」" for e in examples)
    return "\n".join(lines).rstrip() + "\n"


def fit_profile(profile: dict[str, Any], budget_tokens: int) -> dict[str, Any]:
    """Shrink optional sections until the rendered profile fits the budget."""
    trimmed = dict(profile)
    steps: list[tuple[str, Any]] = [
        ("examples", 3),
        ("examples", 2),
        ("openers", 3),
        ("rules", 1),
        ("examples", 1),
        ("vocabulary", 5),
        ("habits", 4),
        ("particles", 3),
        ("examples", 0),
        ("rules", 0),
        ("openers", 0),
        ("particles", 0),
        ("vocabulary", 3),
        ("habits", 2),
        ("summary", ""),
        ("habits", 1),
    ]
    for key, cap in steps:
        if count_tokens(render_markdown(trimmed)) <= budget_tokens:
            break
        if key == "summary":
            trimmed["summary"] = ""
            continue
        value = trimmed.get(key)
        if isinstance(value, list):
            trimmed[key] = value[: int(cap)]
    return trimmed


def validate_profile(profile: dict[str, Any], corpus: list[str], budget_tokens: int) -> list[str]:
    """Gate a candidate profile. Returns a list of human-readable problems."""
    errors: list[str] = []
    if not profile.get("habits"):
        errors.append("profile has no habits")
    for key in ("examples", "rules"):
        for quote in profile.get(key) or []:
            if not isinstance(quote, str) or not quote.strip():
                errors.append(f"{key} contains an empty quote")
                continue
            if "\n" in quote:
                errors.append(f"{key} quote must stay on one line: {quote[:40]!r}")
            if not any(quote in text for text in corpus):
                errors.append(f"{key} quote is not verbatim from the user: {quote[:40]!r}")
    rendered = render_markdown(profile)
    tokens = count_tokens(rendered)
    if tokens > budget_tokens:
        errors.append(f"profile is {tokens} tokens, over budget {budget_tokens}")
    if not isinstance(profile.get("version"), int) or profile.get("version", 0) < 1:
        errors.append("profile version must be a positive integer")
    return errors


_STYLE_SYSTEM = (
    "You maintain a concise writing-style profile for an assistant that should sound like the user.\n"
    "Return ONLY a JSON object with keys: summary (string, <=120 Chinese chars), "
    "habits (array of <=6 short Chinese strings describing length, tone, punctuation, particles, "
    "openers, code-switching), vocabulary (array of <=8 recurring English technical words).\n"
    "Base every statement on the provided messages; do not invent facts or names."
)


def _parse_json_object(raw: str) -> dict[str, Any]:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("model did not return a JSON object")
    value = json.loads(text[start : end + 1])
    if not isinstance(value, dict):
        raise ValueError("model returned non-object JSON")
    return value


def llm_refine_profile(
    profile: dict[str, Any],
    texts: list[str],
    spec: CompressSpec,
) -> dict[str, Any]:
    """Let the configured LLM rewrite summary/habits/vocabulary (never examples)."""
    from ..distill.llm import LlmStudent

    if not spec.api_key_env:
        raise RuntimeError("no api_key_env configured")
    student = LlmStudent(
        base_url=spec.base_url,
        model=spec.model_name,
        api_key_env=spec.api_key_env,
        timeout=spec.timeout,
        temperature=0.0,
    )
    recent = texts[-80:]
    user = (
        "Current deterministic profile:\n"
        + json.dumps({k: profile.get(k) for k in ("stats", "habits", "openers", "latin_words")}, ensure_ascii=False)
        + "\n\nUser messages (JSON array):\n"
        + json.dumps(recent, ensure_ascii=False)
    )
    raw = student._post(_STYLE_SYSTEM, user, 700)  # type: ignore[attr-defined]
    data = _parse_json_object(raw)

    refined = dict(profile)
    summary = data.get("summary")
    if isinstance(summary, str) and summary.strip():
        refined["summary"] = summary.strip()[:200]
    habits = [str(h).strip() for h in (data.get("habits") or []) if str(h).strip()]
    if 1 <= len(habits) <= 6 and all(len(h) <= 160 for h in habits):
        refined["habits"] = habits
    vocab = [str(w).strip() for w in (data.get("vocabulary") or []) if str(w).strip()]
    if 1 <= len(vocab) <= 8 and all(len(w) <= 30 for w in vocab):
        refined["vocabulary"] = vocab
    refined["mode"] = "llm"
    return refined
