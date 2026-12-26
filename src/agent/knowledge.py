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
        and isinstance(row.get("subject", ""), str)
        and isinstance(row.get("source_excerpt", ""), str)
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
    local_reply: str = ""


def local_clock():
    now = datetime.now().astimezone()
    return {
        "日期": f"{now:%Y年%m月%d日}",
        "星期": f"星期{'一二三四五六日'[now.weekday()]}",
        "时间": f"{now:%H:%M}",
        "UTC偏移": f"{now:%z}",
    }


def device_clock_request(text):
    return bool(re.fullmatch(
        r"(?:请|顺便)?(?:帮我)?(?:看一下|看看|看下|查一下|查查)"
        r"这台(?:设备|电脑)(?:现在)?(?:的)?(?:日期和时间|时间)",
        compact(text).strip("!?。"),
    ))


def clock(text):
    query = re.sub(r"^(?:请问|问一下|告诉我)[,，]?", "", compact(text).strip("!?。，,"))
    query = re.sub(r"[吗呀啊呢]$", "", query)
    if device_clock_request(text):
        reading = local_clock()
        reply = f"现在是 {reading['时间']}。"
        if "日期" in query:
            reply = f"今天是{reading['日期']}，{reading['星期']}，" + reply
        return {"系统时钟": reply}
    if re.fullmatch(
        r"(?:现在|当前|此刻|本机)(?:的)?(?:时间(?:是)?(?:多少|什么)?|(?:是)?几点(?:钟)?了?)|几点了",
        query,
    ):
        return {"系统时钟": f"现在是 {local_clock()['时间']}。"}
    if re.fullmatch(
        r"(?:今天|现在|当前)(?:的|是)?(?:几号|几月几[号日]|星期几|周几|日期(?:是)?(?:多少|什么)?)",
        query,
    ):
        reading = local_clock()
        return {"系统时钟": f"今天是{reading['日期']}，{reading['星期']}。"}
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
    cleaned = re.sub(r"(?:我?不是问|不问|不关心|先不说|别说)[^,。?!]*[,。?!]", "", compact(text.replace("\n", "。")))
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
    r"余位|空位|有位|还有位|名额|剩几|还剩|满了|还有空|还有课吗|还有课没|还能约吗|还能报吗|还能报名吗|能约上吗|报满|满员|"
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
    r"拜拜|再见|哈哈+|呵呵+|嘿嘿+)[呀啊呢哇啦]*[!！。.,，~～?？]*$"
)

# 极短确认词（「需要」「可以」「是的」）没有自己的问题：planner 会带着历史把它改写成上一个问题
# （真机：「需要我帮你登记收件信息吗」→ 回「需要」→ 被改写成「作品从制作到烧好需要多久？」→ 答 10~14 天），
# 识别不了在确认什么就直接澄清，不交给 planner。
SHORT_ACK_RE = re.compile(
    r"^(?:需要|要|可以|可以的|行|嗯+|哦+|是的|对的?|对)[!！。.,，~～]*$"
)

# 带称呼的寒暄（「美女，你在吗」「老板你好」「谢谢老师」）：整句由招呼词/称呼词拼成、没夹带业务问题。
# 之前只认整句「你好/在吗」，真机「美女，你在吗」没被拦住，planner 带着历史把它改写成了
# 「我的地址是什么」→ 指代不明澄清，答得莫名其妙。
CHAT_WORD_RE = re.compile(
    r"^(?:美女|帅哥|老板|亲+|老师|小姐姐|小哥哥|你好|您好|在吗|在不在|在嘛|你在吗|哈喽|hello|hi|"
    r"早安|早上好|下午好|晚上好|晚安|谢谢|多谢|感谢|辛苦了|好的|好哒|好嘞|收到|明白|了解|知道了|"
    r"嗯+|哦+|ok|拜拜|再见|哈哈+|呵呵+|嘿嘿+|呀|啊|呢|哇|啦)+$"
)


def is_pure_chat(text):
    parts = [p for p in re.split(r"[\s，,。.!！~～?？、]+", text or "") if p]
    return bool(parts) and all(CHAT_WORD_RE.match(p) for p in parts)

HISTORY_RECALL_RE = re.compile(
    r"刚才问|刚刚问|之前问|前面问|上[一]?[次句轮条]问|问了什?么|问过(?:你|您)?什?么|聊了什?么|聊过什?么"
)
MEMORY_RECALL_RE = re.compile(
    HISTORY_RECALL_RE.pattern + "|"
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


def _shares_words(original, rewritten):
    """原句和 planner 改写句有没有至少一个两字片段重合（防带历史改写跑偏）。"""
    a, b = compact(original), compact(rewritten)
    if len(a) < 2 or len(b) < 2:
        return True
    return any(a[i : i + 2] in b for i in range(len(a) - 1))


# 省略主语的追问：planner 带着很长的历史偶尔还是改写不出来，原样判 clarify。
# 不枚举具体问法（多少钱/学费/多贵/多久/几点…都算），只要求原句没点名课程 + 带疑问/属性信号；
# 用最近已答内容里出现过的课程名补全，仍不明确就沿用澄清结果。
ELLIPSIS_ASK_RE = re.compile(r"[?？]|多少|几|多(?:久|长|贵|钱)|什么|啥|怎|哪|吗|贵|便宜|价格|费用|收费|钱|时间")
PRICE_ASK_RE = re.compile(r"多少钱|多贵|一节(?:课)?多少|多少(?:块|元|钱)|价格|报价|学费|总价|单价|人均|每人|收费|费用|得花多少|一共多少|合计多少")
IMPLICIT_PRICE_RE = re.compile(r"^(?:那|这个|那个|前面那个|一节|学费|多贵)")
AVAILABILITY_ASK_RE = re.compile(r"余位|空位|还有位|名额|剩几|还剩|满员|报满|满了|还有空|还能(?:约|报)")
AVAILABILITY_REPLY = "我这里看不到实时余位，需要向老师确认一下。"
FIELD_PATTERNS = {
    "price": PRICE_ASK_RE,
    "schedule": re.compile(r"几点(?:开课|上课|开始)|(?:哪天|什么时候|什么时间)(?:开课|上课)|开课时间|排课|有课"),
    "duration": re.compile(r"多久|多长时间|几小时|时长|几天"),
}
SUBJECT_STOPWORDS = {
    "周末", "体验课", "陶艺课", "课程", "费用", "价格", "收费", "时间", "地址", "作品",
    "成品", "烧好", "烧制", "自取", "快递", "老师", "课程费用", "作品领取",
}
TIME_TERM_RE = re.compile(r"^(?:(?:周|星期|礼拜)[一二三四五六日天]|每天|平时|工作日|上午|下午|中午|晚上|早上|\d+点)$")


def _subject_terms(row):
    for term in [row.get("subject", ""), row.get("title", ""), *row.get("topic", [])]:
        term = compact(term)
        if (
            2 <= len(term) <= 8
            and term not in SUBJECT_STOPWORDS
            and not TIME_TERM_RE.match(term)
        ):
            yield term


def _has_explicit_subject(rows, text):
    """原句自己是否已经点名某门课/项目（手捏陶、拉坯、彩绘、周末陶艺课…）。"""
    q = compact(text)
    return any(term in q for row in rows for term in _subject_terms(row))


def recent_subject(rows, history):
    """最近一轮问答里唯一对应到知识库的课程/项目名（手捏陶体验课）；同时提到多门课或没提到就返回空。"""
    last = next(((q, a) for q, a in reversed(history[-2:]) if a and not is_pure_chat(q)), None)
    if last is None:
        return ""
    q, a = last
    haystack = compact(f"{q} {a}")
    terms = {term for row in rows for term in _subject_terms(row) if term in haystack}
    if not terms:
        return ""
    longest = max(terms, key=len)
    # 同一门课的长短写法（手捏陶 / 手捏陶体验课）归并；出现两门课（手捏陶 + 拉坯）说明指代不明，不猜
    return longest if all(t in longest or longest in t for t in terms) else ""


def _priced_rows(rows, text):
    query = compact(text)
    return [
        row for row in rows if "unit_price" in row
        and any(term in query for term in _subject_terms(row))
    ]


def _local_comparison(rows, text, history):
    if not PRICE_ASK_RE.search(text) or not re.search(r"分别|各自|各多少钱", text):
        return None
    matches = _priced_rows(rows, text)
    if not matches and re.search(r"这两门|那两门|这两种|它们", text):
        recent = "。".join(f"{q}。{a}" for q, a in history[-2:] if a)
        matches = _priced_rows(rows, recent)
        if len(matches) != 2:
            matches = []
    if len(matches) < 2:
        return Plan(text, mode="clarify")
    subjects = [r.get("subject", r["title"]) for r in matches]
    if len(set(subjects)) != len(subjects):
        return Plan(text, mode="missing")
    people = count(text)
    replies = []
    for row, subject in zip(matches, subjects):
        amount = row["unit_price"]
        reply = f"{subject}每人 {amount} 元"
        if people and people > 1 and not re.search(r"人均|单价|每人", text):
            reply += f"，{people} 人共 {people * amount} 元"
        replies.append(reply)
    return Plan(text, tuple(r["title"] for r in matches), local_reply="。".join(replies) + "。")


def _local_availability(rows, text, history):
    if not AVAILABILITY_ASK_RE.search(text):
        return None
    parts = re.split(r"[,。!?]+|(?:以及|另外|还有就是|顺便)", text)
    known = [part for part in parts if part and not AVAILABILITY_ASK_RE.search(part)]
    if len(known) == 1 and PRICE_ASK_RE.search(known[0]) and not any(
        compact(term) in known[0] for row in rows for term in row.get("unavailable", [])
    ):
        price_plan = local_plan(rows, known[0], history)
        prices = [r for r in rows if r["title"] in price_plan.titles and "unit_price" in r]
        if len(prices) == 1:
            row = prices[0]
            subjects = _priced_rows(rows, known[0])
            if len(subjects) == 1 and subjects[0]["title"] == row["title"]:
                quote = estimate(rows, (row["title"],), known[0], [])
                if not quote:
                    quote = f"每人 {row['unit_price']} 元。"
                reply = f"{row.get('subject', row['title'])}{quote}{AVAILABILITY_REPLY}"
                return Plan(text, (row["title"],), local_reply=reply)
    return Plan(text, mode="missing", local_reply=AVAILABILITY_REPLY)


def _rewrite_changes_fields(original, rewritten):
    requested = {field for field, pattern in FIELD_PATTERNS.items() if pattern.search(original)}
    rewritten_fields = {field for field, pattern in FIELD_PATTERNS.items() if pattern.search(rewritten)}
    if requested and not requested.issubset(rewritten_fields):
        return True
    if "price" in rewritten_fields and "price" not in requested and requested:
        return True
    return bool(count(original) and count(rewritten) != count(original))


def resolve(rows, text, history, planner=None):
    from .memory import learn

    query = current_question(text)
    compact_text = compact(text)
    # Pure memory/history recall ("我刚才问了什么"/"我叫什么") must stay in chat mode so history is preserved
    if MEMORY_RECALL_RE.search(compact_text) and not any(
        pattern.search(part)
        for part in re.split(r"[,。!?]", query)
        if not MEMORY_RECALL_RE.search(part)
        for pattern in FIELD_PATTERNS.values()
    ):
        return Plan(text.strip(), (), "chat")
    # Pure greeting/thanks must stay chat without asking the planner: with a busy history qwen rewrote 「你好」 into an
    # old price question (「两个人参加手捏陶体验课一共多少钱」→ 336 元) and the fact check turned it into 事实需复核.
    if PURE_CHAT_RE.match(compact_text) or is_pure_chat(text):
        return Plan(text.strip(), (), "chat")
    if SHORT_ACK_RE.match(compact_text):
        return Plan(text.strip(), (), "clarify")
    scoped_plan = _local_availability(rows, query, history) or _local_comparison(rows, query, history)
    if scoped_plan:
        return scoped_plan
    if PRICE_ASK_RE.search(query) and IMPLICIT_PRICE_RE.search(query) and not _priced_rows(rows, query):
        recent = next(((q, a) for q, a in reversed(history[-2:]) if a and not is_pure_chat(q)), None)
        subjects = _priced_rows(rows, "。".join(recent)) if recent else []
        if len(subjects) > 1:
            return Plan(text, mode="clarify")
        if planner is None and len(subjects) == 1 and not HARD_MISSING_FACT_RE.search(
            PRICE_ASK_RE.sub("", query)
        ):
            subject = subjects[0]
            return Plan(f"{subject.get('subject', subject['title'])} {text}", (subject["title"],))
    # Pure preference/name setting ("以后要叫我小满") with no business question stays in chat mode
    if learn(text) and not _has_direct_kb_signal(rows, query) and not _stem_fallback_titles(rows, query):
        return Plan(text.strip(), (), "chat")
    if any(compact(term) in query for row in rows for term in row.get("unavailable", [])):
        return Plan(query, mode="missing")
    if planner:
        # The model receives the original question and only the recent turns used for reference resolution.
        plan = planner(text, history[-2:], rows)
        rewritten = current_question(plan.query)
        if plan.mode == "answer" and _rewrite_changes_fields(query, rewritten):
            return local_plan(rows, query, history)
        if plan.mode == "answer" and PRICE_ASK_RE.search(query) and not re.search(r"包含|包括|加烧|改期|退款", query):
            subject_text = query
            if not _priced_rows(rows, query) and re.search(r"^(?:那|这个|那个)|一节(?:课)?多少", query):
                subject_text = recent_subject(rows, history) or query
            subjects = _priced_rows(rows, subject_text)
            selected_prices = [r for r in rows if "unit_price" in r and r["title"] in plan.titles]
            if len(subjects) == 1 and selected_prices and subjects != selected_prices:
                allowed_title = subjects[0]["title"]
                wrong_titles = {r["title"] for r in selected_prices}
                titles = tuple(dict.fromkeys(allowed_title if t in wrong_titles else t for t in plan.titles))
                plan = Plan(text, titles)
        # 防"改写幻觉"：planner 带着历史把原句改写成毫不相干的问题（「你好」→「两个人多少钱」、「美女，你在吗」→「我的地址是什么」）。
        # 原句与改写句没有任何两字片段重合、原句也没有指代词时，不采信这次改写，改用本地匹配。
        if plan.query and not _shares_words(text, plan.query) and not re.search(
            "这个|那个|这些|那些|它|它们|这种|那种|这样|那样|上次|刚才|前面|上面|那|呢", text
        ):
            return local_plan(rows, query, history)
        # 省略主语的追问被 planner 原样判成 clarify（「一节课多少钱」「学费多少」「多贵」）：
        # 原句自己没点名课程 → 用上一轮聊到的课程名补全；本地词表能唯一命中就直接答，否则带主语再问一次 planner。
        if plan.mode == "clarify" and not _has_explicit_subject(rows, text) and ELLIPSIS_ASK_RE.search(text):
            subject = recent_subject(rows, history)
            if subject:
                prices = _priced_rows(rows, subject) if PRICE_ASK_RE.search(query) else []
                if len(prices) == 1:
                    return Plan(f"{subject} {text}", (prices[0]["title"],))
                recovered = local_plan(rows, f"{subject} {text}", history)
                if recovered.mode == "answer" and len(recovered.titles) == 1:
                    return recovered
        # 问「多久能拿 / 要多久」这类时长问题：模型偶尔会把「作品领取」和「作品烧制周期」一起勾上，
        # 只要标题里有自证是时长条目的（duration == title），就只保留时长条目。
        if (
            plan.mode == "answer"
            and len(plan.titles) > 1
            and re.search("多久|多长时间|几小时|时长|几天|什么时候", plan.query or query)
            and not any(pattern.search(query) for field, pattern in FIELD_PATTERNS.items() if field != "duration")
        ):
            by_title = {r["title"]: r for r in rows}
            durations = [t for t in plan.titles if by_title.get(t, {}).get("duration") == t]
            if durations:
                plan = Plan(plan.query, tuple(durations), plan.mode)
        # 复合问题「周末有课吗？然后两个人是多少钱」：planner 容易把三门课全勾上（多个 unit_price），
        # estimate 要求恰好一个收费条目才算得出核算 → 模型自己硬算（398 元）→ 事实需复核 → 转人工。
        # 问价但没点名 拉坯/彩绘 时，收成「周末陶艺课 + 课程费用」，让核算按 168 元/人算出总价。
        if (
            plan.mode == "answer"
            and re.search("多少钱|价格|费用|收费|几块", query)
            and not re.search("拉坯|彩绘|手绘|釉下", query)
        ):
            by_title = {r["title"]: r for r in rows}
            priced = [t for t in plan.titles if "unit_price" in by_title.get(t, {})]
            if len(priced) >= 2:
                keep = [t for t in plan.titles if t not in priced]
                for extra in ("周末陶艺课", "课程费用"):
                    if extra in by_title and extra not in keep:
                        keep.append(extra)
                plan = Plan(plan.query, tuple(keep), plan.mode)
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
