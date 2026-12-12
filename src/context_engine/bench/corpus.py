"""A deterministic benchmark corpus: synthetic office history with known answers.

The point is not to imitate a public leaderboard. It is to answer, offline and
reproducibly, the only question this engine is accountable for:

    given a pile of dated notes, does the pack actually contain the fact the
    question needs — and what did it cost in tokens?

DolphinBench and friends measure an *agent* doing office work end to end; that
needs a harness, a live model and an app simulator. What can be measured here,
with no network and no model, is the retrieval-and-assembly half:

* every task has one fact that exists **only in the corpus**, never in the
  question (the "fails without history" property, by construction);
* the answer is a unique literal (date, code, name, room), so grading is exact
  substring matching instead of a judge;
* the same seed always produces the same corpus, so two engines can be compared
  on identical inputs.

Three personas, three kinds of record (email / calendar / doc / chat), Chinese
text with a few English identifiers — the mix this engine is tuned for.
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass, field
from pathlib import Path

SURNAMES = ["林", "陈", "赵", "周", "吴", "郑", "孙", "钱", "冯", "褚"]
GIVEN = ["晓", "磊", "静", "涛", "敏", "强", "洋", "琳", "博", "曦"]
ROOMS = ["A301", "B204", "C110", "D508", "E702", "F405"]
PROJECTS = ["AX", "BX", "CX", "DX", "EX"]
TOPICS = ["季度预算", "版本发布", "客户投诉", "招聘计划", "机房搬迁", "安全审计", "接口联调", "灰度方舟"]
PREFERENCES = ["周会改到周四下午", "不要周五发版", "变更走双人复核", "日志留存 90 天", "周报用表格不用 PPT"]


def _name(rng: random.Random) -> str:
    return rng.choice(SURNAMES) + rng.choice(GIVEN)


def _date(rng: random.Random) -> str:
    month = rng.randint(1, 12)
    day = rng.randint(1, 28)
    return f"2026-{month:02d}-{day:02d}"


def _code(rng: random.Random) -> str:
    return f"{rng.choice(PROJECTS)}-{rng.randint(1000, 9999)}"


@dataclass
class Record:
    """One item of history plus the facts a question can ask for."""

    id: str
    persona: str
    kind: str
    date: str
    text: str
    facts: dict[str, str] = field(default_factory=dict)
    path: str = ""


@dataclass
class Task:
    id: str
    question: str
    answer: str
    source_id: str
    fact: str  # which field the question asks about
    source_path: str = ""

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "question": self.question,
            "answer": self.answer,
            "source": self.source_id,
            "fact": self.fact,
        }


def generate_corpus(root: str | Path, seed: int = 7, per_persona: int = 30) -> list[Record]:
    """Write the corpus under ``root`` and return the records it contains."""
    rng = random.Random(seed)
    root = Path(root)
    records: list[Record] = []
    for persona in ("alice", "bob", "carol"):
        base = root / persona
        (base / "mail").mkdir(parents=True, exist_ok=True)
        (base / "calendar").mkdir(parents=True, exist_ok=True)
        (base / "docs").mkdir(parents=True, exist_ok=True)
        for i in range(per_persona):
            kind = ("email", "calendar", "doc", "chat")[i % 4]
            date = _date(rng)
            owner = _name(rng)
            other = _name(rng)
            # a unique code per record: the question can name the topic, and the
            # corpus still holds many records that talk about 预算/发布/审计
            topic_code = _code(rng)
            topic = f"{rng.choice(TOPICS)} {topic_code}"
            if kind == "email":
                code, cc = topic_code, _name(rng)
                text = (
                    f"时间 {date}，邮件主题：{topic}。\n"
                    f"发件人 {owner}，收件人 {other}，请把回复抄送 {cc}。\n"
                    f"关联项目代号 {code}，本邮件结论以此为准。\n"
                )
                facts = {"owner": owner, "cc": cc, "code": code, "date": date}
                path = base / "mail" / f"{date}-{i}.md"
            elif kind == "calendar":
                room = rng.choice(ROOMS)
                text = (
                    f"日程：{topic} 评审会。\n"
                    f"时间 {date} 14:00，地点 {room}，主持 {owner}。\n"
                    f"参会人需提前 10 分钟到场。\n"
                )
                facts = {"owner": owner, "room": room, "date": date}
                path = base / "calendar" / f"{date}-{i}.md"
            elif kind == "doc":
                code = topic_code
                text = (
                    f"# {topic} 纪要（{date}）\n\n"
                    f"负责人 {owner}，评审人 {other}，项目代号 {code}。\n"
                    f"结论：按 {date} 的排期推进，逾期需重新评审。\n"
                )
                facts = {"owner": owner, "code": code, "date": date}
                path = base / "docs" / f"{topic}-{i}.md"
            else:
                pref = rng.choice(PREFERENCES)
                text = (
                    f"{date} 聊天记录：{other} 提醒我，{owner} 的偏好是{pref}。\n"
                    f"记得下次按这个来。\n"
                )
                facts = {"pref": pref, "owner": owner, "date": date}
                path = base / "mail" / f"chat-{date}-{i}.md"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            records.append(
                Record(
                    id=f"{persona}-{i}-{kind}",
                    persona=persona,
                    kind=kind,
                    date=date,
                    text=text,
                    facts=facts,
                    path=str(path),
                )
            )
    return records


_TEMPLATES = {
    "owner": ["{topic} 这件事是谁负责的？"],
    "cc": ["{topic} 那封邮件要求抄送给谁？"],
    # asking FOR the code cannot also quote it, so it uses the plain topic + date
    "code": ["{date} 那件「{plain}」的事，项目代号是什么？"],
    "room": ["{topic} 评审会在哪个会议室？"],
    "pref": ["{plain} 这件事上，{owner} 的偏好是什么？"],
    "date": ["{topic} 定在哪一天？"],
}


def generate_tasks(records: list[Record], limit: int | None = None) -> list[Task]:
    """One question per record, asking for a fact the question never states.

    The asked field rotates per record, so the suite covers owner / cc / code /
    room / preference / date instead of testing one template 90 times.
    """
    tasks: list[Task] = []
    for index, record in enumerate(records):
        facts = [(fact, answer) for fact, answer in record.facts.items() if fact in _TEMPLATES]
        if not facts:
            continue
        fact, answer = facts[index % len(facts)]
        topic = _topic_of(record.text)
        plain = _plain_topic(record.text)
        question = _TEMPLATES[fact][0].format(topic=topic, plain=plain, date=record.date, owner=answer)
        if answer in question:  # the question must not leak the answer
            continue
        tasks.append(
            Task(
                id=f"{record.id}#{fact}",
                question=question,
                answer=answer,
                source_id=record.id,
                fact=fact,
                source_path=record.path,
            )
        )
    if limit:
        tasks = tasks[:limit]
    return tasks


_CODE = re.compile(r"\b[A-Z]{2}-\d{4}\b")


def _topic_of(text: str) -> str:
    """Topic plus its unique project code — the code is what makes a question
    identify exactly one record, and it is how a real user would ask."""
    topic = next((t for t in TOPICS if t in text), "")
    if not topic:
        for line in text.splitlines():
            line = line.strip("# ").strip()
            if line:
                topic = line.split("（")[0][:12]
                break
    code = _CODE.search(text)
    return f"{topic} {code.group(0)}" if code else (topic or "这件事")


def _plain_topic(text: str) -> str:
    """Topic without the project code, for questions that must ask for it."""
    topic = next((t for t in TOPICS if t in text), "")
    if topic:
        return topic
    for line in text.splitlines():
        line = line.strip("# ").strip()
        if line:
            return line.split("（")[0][:12]
    return "这件事"


def negative_tasks(count: int = 20) -> list[str]:
    """Questions the corpus cannot answer — a false-positive check."""
    return [f"三体舰队的补给编号是多少？第 {i} 号问题的答案" for i in range(count)]
