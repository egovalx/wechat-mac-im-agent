"""Local retrieval, scope resolution and exact arithmetic for small FAQ collections."""

import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


def compact(text):
    return re.sub(r"[\s\u200b-\u200d\ufeff]", "", unicodedata.normalize("NFKC", text)).casefold()


def knowledge(path: Path | None):
    rows = json.loads(path.read_text("utf-8")) if path else []
    if not isinstance(rows, list) or not all(
        isinstance(row, dict)
        and isinstance(row.get("keywords"), list)
        and row["keywords"]
        and isinstance(row.get("topic", []), list)
        and isinstance(row.get("unavailable", []), list)
        and isinstance(row.get("duration", ""), str)
        and isinstance(row.get("question", ""), str)
        and isinstance(row.get("verbatim", False), bool)
        and all(
            isinstance(s, str) and s.strip()
            for s in [
                row.get("title"),
                row.get("answer"),
                *row["keywords"],
                *row.get("topic", []),
                *row.get("unavailable", []),
            ]
        )
        and ("unit_price" not in row or (type(row["unit_price"]) is int and row["unit_price"] > 0))
        for row in rows
    ):
        raise ValueError("知识库需要 title、keywords 数组和 answer，请参考 config/agent_demo.json")
    titles = {r["title"] for r in rows}
    if len(titles) != len(rows) or any("duration" in r and r["duration"] not in titles for r in rows):
        raise ValueError("知识库标题须唯一，duration 须引用已有标题")
    return rows


@dataclass(frozen=True)
class Plan:
    query: str
    titles: tuple[str, ...] = ()
    mode: str = "answer"


def clock(text):
    if re.search(r"(今天|现在).{0,3}(几号|日期|星期|周几|时间|几点了)", text):
        now = datetime.now().astimezone()
        return {"系统时钟": f"今天是{now:%Y年%m月%d日}，星期{'一二三四五六日'[now.weekday()]}，现在是{now:%H:%M}。"}
    return {}


def count(text):
    digits = "零一二三四五六七八九十"
    if re.search("我俩|咱俩|我们俩|双人|我和(一个|一位)朋友", text):
        return 2
    match = re.search(
        r"(?<![\d一二三四五六七八九十两])([1-9]\d?|[一二三四五六七八九]?十[一二三四五六七八九]?|[一二三四五六七八九两])(?:个人|人|位)",
        compact(text),
    )
    if match:
        value = match[1].replace("两", "二")
        if "十" in value:
            tens, ones = value.split("十")
            return 10 * digits.index(tens or "一") + digits.index(ones or "零")
        return int(value) if value.isdecimal() else digits.index(value)
    return None


def estimate(rows, titles, text, history):
    prices = [r["unit_price"] for r in rows if r["title"] in titles and "unit_price" in r]
    if len(prices) != 1 or re.search("人均|每人|单价|一个人|各自", text):
        return ""
    people = count(text)
    if not people and history and history[-1][1] and re.search("一起|一共|总共|合计|总价|那|我们|咱们", text):
        people = count(history[-1][0])
    if people and people > 1:
        return f"每人 {prices[0]} 元，{people} 人一共 {people * prices[0]} 元。"
    return ""


def current_question(text):
    return re.sub(r"(?:我?不是问|不问|不关心|先不说)[^，,。？！\n]*[，,。？！\n]", "", compact(text))


def resolve(rows, text, history, planner=None):
    query = current_question(text)
    if any(compact(term) in query for row in rows for term in row.get("unavailable", [])):
        return Plan(query, mode="missing")
    if planner:
        return planner(text, history, rows)
    return local_plan(rows, query, history)


def local_plan(rows, query, history):
    """Match the requested attribute before the general topic. Only follow this chat's resolved turns."""

    def search(value):
        def rank(field):
            found = []
            for row in rows:
                terms = row.get(field, [])
                score = max((len(w) for w in terms if compact(w) in value), default=0)
                if score:
                    found.append((score, row["title"]))
            return [title for _, title in sorted(found, key=lambda item: -item[0])]

        return rank("keywords"), rank("topic")

    def recent():
        for question, answer in reversed(history):
            if not answer:
                continue
            hits, topics = search(current_question(question))
            if hits or topics:
                return hits or topics
        return []

    hits, topics = search(query)
    by_title = {r["title"]: r for r in rows}
    prices = [r["title"] for r in rows if "unit_price" in r]
    if len(hits) > 1 and re.search("另|包含|包括|含什么|含哪些|还要加钱", query) and not re.search("多少|人均", query):
        hits = [t for t in hits if t not in prices]
    if count(query) and not hits and (re.search("多少|价格|算|钱|花费", query) or set(prices).intersection(recent())):
        hits = prices
    if not hits and re.search("多久|多长时间|要几天|花多长", query):
        candidates = topics or recent()
        durations = {by_title[t]["duration"] for t in candidates if "duration" in by_title[t]}
        if len(durations) != 1:
            return Plan(query, mode="clarify")
        hits = list(durations)
    if not hits and not topics and re.search("再说|再讲|重复|没听清", query):
        hits = recent()
    selected = tuple((hits or topics)[:3])
    if selected:
        parts = []
        for title in selected:
            row = by_title[title]
            part = row.get("question", title)
            if "unit_price" in row and estimate(rows, [title], query, history):
                people = count(query) or count(history[-1][0])
                part = f"{people} 人的{title}合计多少"
            parts.append(part)
        return Plan("，".join(parts) + "？", selected)
    if re.search("那个|这个|它|那呢|怎么弄|哪一个", query):
        return Plan(query, mode="clarify")
    return Plan(query, mode="chat")


def measurements(text):
    """Compare supported quantities as (value, unit), including Chinese numerals and ranges."""
    key = compact(text)
    number = r"(?:\d+(?:\.\d+)?|[一二三四五六七八九十两]+)"
    pattern = rf"({number})(?:(?:到|至|[-~—–])({number}))?个?(元|块钱|块(?!泥)|天|小时|分钟|%|件)"
    values = set()
    for match in re.finditer(pattern, key):
        unit = match[3]
        if unit in ("块", "块钱"):
            unit = "元"
        for value in match[1], match[2]:
            if value:
                normalized = count(value + "人") if not value[0].isdigit() else None
                values.add((str(normalized) if normalized else value, unit))
    return values
