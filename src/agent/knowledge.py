"""Local retrieval, scope resolution and exact arithmetic for small FAQ collections."""

import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


def compact(text):
    return re.sub(r"[\s\u200b-\u200d\ufeff]", "", unicodedata.normalize("NFKC", text)).casefold()


def validate_rows(rows):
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


def knowledge(path: Path | None):
    rows = json.loads(path.read_text("utf-8")) if path else []
    return validate_rows(rows)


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
    if re.search(r"我俩|咱俩|我们俩|双人|俩人|我和(?:一个|一位)?(?:朋友|闺蜜|对象|男朋友|女朋友|老公|老婆)", text):
        return 2
    if re.search(r"一家三口|三口人|三口之家", text):
        return 3
    if re.search(r"一家四口|四口人|四口之家", text):
        return 4
    match = re.search(
        r"(?<![\d一二三四五六七八九十两第])([1-9]\d?|[一二三四五六七八九]?十[一二三四五六七八九]?|[一二三四五六七八九两])(?:个人|人|位)",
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
    if not people and history and re.search("一起|一共|总共|合计|总价|那|我们|咱们", text):
        for question, answer in reversed(history[-2:]):
            if answer:
                people = count(question)
                if people:
                    break
    if people and people > 1:
        return f"每人 {prices[0]} 元，{people} 人一共 {people * prices[0]} 元。"
    return ""


def current_question(text):
    cleaned = re.sub(r"(?:我?不是问|不问|不关心|先不说|别说)[^，,。？！\n]*[，,。？！\n]", "", compact(text))
    # Strip negated availability background such as "我工作日没空，周六有课吗？"
    return re.sub(
        r"(?:我?平时|工作日|周一到周五|周一至周五|周[一二三四五])(?:都)?(?:没空|没时间|上不了|去不了|不行|没法去|要上班)[^，,。？！\n]*[，,。？！\n]?",
        "",
        cleaned,
    )


OUT_OF_SCOPE_RE = re.compile(
    r"天气|气温|下雨|股票|基金|代码|python|javascript|翻译|新闻|电影票|外卖|挂号|医院|机票|酒店|彩票|招聘|应聘|工资|wifi密码|无线网"
)

HARD_MISSING_FACT_RE = re.compile(
    r"余位|空位|有位|还有位|名额|剩几|还剩|满了|还有空|"
    r"退费|退款|退钱|能退|退多少|取消|"
    r"停车|车位|"
    r"打折|优惠|折扣|团购|学生价|半价|会员价|便宜点|少算|抹零|"
    r"发票|开票|专票|普票|收据|报销|"
    r"运费|邮费|快递多少钱|快递多久|多久送到|顺丰|"
    r"工作日|周[一二三四五]|平时|"
    r"多少钱|价格|费用|收费|报价|学费|押金|几点|几号|哪天|地址|在哪|电话|联系方式|微信号"
)


def business_overview(rows) -> list[str]:
    """Return available KB topic titles (no raw prices/numbers) for natural soft-consulting guidance."""
    return [row["title"] for row in rows if row.get("title")][:24]

PURE_CHAT_RE = re.compile(
    r"^(?:你好|您好|在吗|在不在|哈喽|hello|hi|早安|早上好|下午好|晚上好|晚安|"
    r"谢谢|多谢|感谢|辛苦了|好的|好哒|好嘞|收到|明白|了解|知道了|嗯+|哦+|ok|好的谢谢|谢谢啦|不客气|"
    r"拜拜|再见|哈哈+|呵呵+|嘿嘿+)[!！。.,，~～?？]*$"
)

MEMORY_RECALL_RE = re.compile(
    r"刚才问|刚刚问|之前问|前面问|上[一]?[次句轮条]问|问了什?么|问过什?么|聊了什?么|聊过什?么|"
    r"我叫什?么|我是谁|记得我|记住了什?么|我的偏好|我喜欢什?么|你还记得|记住我"
)

GENERAL_INQUIRY_STEMS = (
    "课程",
    "服务",
    "产品",
    "项目",
    "套餐",
    "价格",
    "费用",
    "收费",
    "报价",
    "学费",
    "时间",
    "营业",
    "地址",
    "路线",
    "预约",
    "报名",
    "改期",
    "售后",
    "保修",
    "退款",
)


def _has_direct_kb_signal(rows, query: str) -> bool:
    for row in rows:
        title = compact(row.get("title", ""))
        if title and title in query:
            return True
        if any(compact(w) in query for w in row.get("keywords", [])):
            return True
        if any(compact(w) in query for w in row.get("topic", [])):
            return True
    return False


def _stem_fallback_titles(rows, query: str) -> tuple[str, ...]:
    """Recover broad domain inquiries (e.g. '有什么课程') on arbitrary custom KBs when planner returned chat."""
    matched_stems = [stem for stem in GENERAL_INQUIRY_STEMS if stem in query]
    if not matched_stems:
        return ()
    scored: list[tuple[int, int, str]] = []
    for idx, row in enumerate(rows):
        hay = compact(f"{row.get('title', '')} {row.get('question', '')} {' '.join(row.get('keywords', []))}")
        hits = sum(1 for stem in matched_stems if stem in hay)
        if not hits:
            continue
        title = row.get("title", "")
        overview_bonus = 2 if any(k in title for k in ("区别", "介绍", "总览", "说明", "目录", "全部")) else 0
        title_bonus = 1 if any(stem in compact(title) for stem in matched_stems) else 0
        scored.append((hits + overview_bonus + title_bonus, -idx, title))
    if not scored:
        return ()
    scored.sort(reverse=True)
    return tuple(dict.fromkeys(title for _, _, title in scored[:3]))


def resolve(rows, text, history, planner=None):
    from .memory import learn

    query = current_question(text)
    compact_text = compact(text)
    # Pure memory/history recall ("我刚才问了什么"/"我叫什么") must stay in chat mode so history is preserved
    if MEMORY_RECALL_RE.search(compact_text):
        return Plan(text.strip(), (), "chat")
    # Pure preference/name setting ("以后要叫我小满") with no business question stays in chat mode
    if learn(text) and not _has_direct_kb_signal(rows, query) and not _stem_fallback_titles(rows, query):
        return Plan(text.strip(), (), "chat")
    if any(compact(term) in query for row in rows for term in row.get("unavailable", [])):
        return Plan(query, mode="missing")
    if planner:
        plan = planner(text, history, rows)
        if plan.mode == "missing" and not plan.titles:
            # Soft consultative/advisory questions ("情侣约会适合吗"/"送礼推荐") without hard missing-fact queries
            # should be answered warmly in consult mode instead of a robotic "不确定" template.
            plan_q = current_question(plan.query)
            if not OUT_OF_SCOPE_RE.search(query) and not HARD_MISSING_FACT_RE.search(query) and not HARD_MISSING_FACT_RE.search(plan_q):
                plan = Plan(plan.query or text.strip(), (), "consult")
        if plan.mode in ("chat", "consult") and not plan.titles and not PURE_CHAT_RE.match(compact_text):
            candidates = [query]
            plan_q = current_question(plan.query)
            if plan_q and plan_q not in candidates:
                candidates.append(plan_q)
            for cand in candidates:
                if _has_direct_kb_signal(rows, cand):
                    recovered = local_plan(rows, cand, history)
                    if recovered.mode == "answer" and recovered.titles:
                        return Plan(plan.query or recovered.query, recovered.titles, "answer")
            if plan.mode == "chat" and not OUT_OF_SCOPE_RE.search(query):
                for cand in candidates:
                    stem_titles = _stem_fallback_titles(rows, cand)
                    if stem_titles:
                        return Plan(plan.query or f"{text.strip().rstrip('？?')}？", stem_titles, "answer")
        return plan
    return local_plan(rows, query, history)


def local_plan(rows, query, history):
    """Match the requested attribute before the general topic. Only follow this chat's resolved turns."""
    by_title = {r["title"]: r for r in rows}
    prices = [r["title"] for r in rows if "unit_price" in r]
    default_price = prices[0] if prices else None
    specific_prices = [t for t in prices if t != default_price]

    def search(value):
        def rank(field):
            found = []
            for row in rows:
                terms = row.get(field, [])
                if field == "keywords" and row.get("title"):
                    terms = [*terms, row["title"]]
                score = max((len(w) for w in terms if compact(w) in value), default=0)
                if score:
                    found.append((score, row["title"]))
            return [title for _, title in sorted(found, key=lambda item: -item[0])]

        hits, topics = rank("keywords"), rank("topic")
        specific = [t for t in specific_prices if t in hits or t in topics]
        if specific and not re.search("手捏", value):
            hits = [t for t in hits if t not in {default_price, "周末陶艺课"}]
            topics = [t for t in topics if t not in {default_price, "周末陶艺课"}]
        return hits, topics

    def recent():
        fallback = []
        for question, answer in reversed(history):
            if not answer:
                continue
            r_hits, r_topics = search(current_question(question))
            found = r_hits or r_topics
            if not found:
                continue
            if not fallback:
                fallback = found
            # If the latest turn was a generic pronoun follow-up ("那我们三个人一共多少？"),
            # keep looking back for a specific course topic unless the turn explicitly named handbuilding.
            if (
                set(found) <= {default_price, "课程时长"}
                and not re.search("手捏|周末|周六|周日", current_question(question))
            ):
                continue
            return found
        return fallback

    hits, topics = search(query)
    if not hits and OUT_OF_SCOPE_RE.search(query):
        return Plan(query, mode="missing")
    explicit_specific = [t for t in specific_prices if t in hits or t in topics]
    explicit_default_course = bool(re.search("手捏", query))
    recent_items = recent()

    # Resolve duration questions ("多久" / "时长") without overwriting unrelated direct matches
    # like "提前多久改期" (课程改期) or "能保管多久" (作品保管与开裂说明).
    if re.search("多久|多长时间|几小时|时长", query):
        duration_hits = [t for t in hits if by_title[t].get("duration") == t]
        # A generic "要上多久？" matched default 课程时长; if the recent topic is another course, follow it.
        if (
            duration_hits == ["课程时长"]
            and not explicit_default_course
            and not re.search("手捏|周末|周六|周日", query)
        ):
            recent_durations = list(
                dict.fromkeys(by_title[t]["duration"] for t in recent_items if "duration" in by_title[t])
            )
            if len(recent_durations) == 1:
                duration_hits = recent_durations
        if duration_hits:
            hits = duration_hits
        elif not hits or all("duration" in by_title[t] for t in hits):
            candidates = explicit_specific or [t for t in hits if "duration" in by_title[t]] or topics or recent_items
            durations = [by_title[t]["duration"] for t in candidates if "duration" in by_title[t]]
            unique = list(dict.fromkeys(durations))
            if len(unique) == 1:
                hits = unique
            elif not hits:
                return Plan(query, mode="clarify")

    # Follow-up about weekday classes right after asking about weekend classes (not store hours).
    if (
        not hits
        and re.search(r"工作日|周[一二三四五]", query)
        and not re.search("营业|开门|关门|打烊|休息|公休", query)
        and any(t in {"周末陶艺课", "拉坯体验课", "釉下彩绘课"} for t in recent_items)
    ):
        return Plan(query, mode="missing")

    if len(hits) > 1 and re.search("另|包含|包括|含什么|含哪些|还要加钱|加烧|多做|多烧|额外烧", query) and not re.search("人均|一节课|体验课多少|课费多少", query):
        hits = [t for t in hits if t not in prices]

    # If the user asks a pure pricing follow-up ("那我们俩呢？" / "多少钱？"), prefer the
    # most recently discussed priced course before falling back to the default course price.
    recent_priced = [t for t in recent_items if t in prices]
    if hits == [default_price] and recent_priced and not explicit_default_course and not re.search("手捏|周末|周六|周日", query):
        hits = [recent_priced[0]]
    if count(query) and not hits and (re.search("多少|价格|算|钱|花费", query) or set(prices).intersection(recent_items)):
        hits = [recent_priced[0]] if recent_priced else ([default_price] if default_price else [])

    # When asking about multi-course comparison/beginner differences, don't dump raw course prices
    # unless the user also asked about price/fee.
    if "零基础与课程区别" in hits and not re.search("多少钱|价格|费用|收费|几点|开课|多久", query):
        hits = ["零基础与课程区别"]

    if not hits and not topics and re.search("再说|再讲|重复|没听清", query):
        hits = recent_items

    selected = tuple((hits or topics)[:3])
    if selected:
        parts = []
        for title in selected:
            row = by_title[title]
            part = row.get("question", title)
            if "unit_price" in row and estimate(rows, [title], query, history):
                people = count(query)
                if not people and history:
                    for q, a in reversed(history[-2:]):
                        if a:
                            people = count(q)
                            if people:
                                break
                if people:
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
    values = set()
    # Handle "一个半小时" / "两个半小时" -> 1.5 小时 / 2.5 小时
    for match in re.finditer(r"([一二三四五六七八九两])个?半(小时|天)", key):
        base = count(match[1] + "人")
        if base is not None:
            values.add((f"{base}.5", match[2]))
    pattern = rf"(?<![这那])({number})(?:(?:到|至|[-~—–])({number}))?个?(?!半)(元|块钱|块(?!泥)|天|小时|分钟|%|件|岁)"
    for match in re.finditer(pattern, key):
        unit = match[3]
        if unit in ("块", "块钱"):
            unit = "元"
        for value in match[1], match[2]:
            if value:
                if value[0].isdigit():
                    norm = value[:-2] if value.endswith(".0") else value
                else:
                    n = count(value + "人")
                    norm = str(n) if n is not None else value
                values.add((norm, unit))
    return values
