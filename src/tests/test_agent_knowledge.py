"""Offline fixtures for provider isolation, structured retrieval, and unsupported claims."""

import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.agent.engine import Agent, Event, LanguageModel, ModelError, offline
from src.agent.knowledge import count, knowledge, measurements
from src.agent.memory import Memory
from src.agent.providers import PROVIDERS, chat_options, select_provider
from src.agent.settings import Settings


@pytest.fixture
def agent():
    settings = replace(Settings.load(demo=True, isolated=True), key="test")
    memory = Memory(":memory:")
    yield Agent(settings, memory, offline)
    memory.db.close()


def ask(agent, text, who="林晓"):
    event = Event(str(agent.memory.db.total_changes), who, text)
    return agent.handle(event, demo=True)


@pytest.mark.parametrize("name", list(PROVIDERS))
def test_providers_have_distinct_keys_and_generation_settings(name):
    spec = PROVIDERS[name]
    params = {
        "AGENT_PROVIDER": name,
        "AGENT_BASE_URL": "https://outside.invalid",
        "AGENT_API_KEY": "unrelated",
        "AGENT_MODEL": "other",
        spec.key_names[-1]: "own",
    }
    assert select_provider(params) == (name, spec.endpoint, spec.model, "own", spec.tokens)
    del params[spec.key_names[-1]]
    assert not select_provider(params)[3]
    options = chat_options(SimpleNamespace(provider=name, model=spec.model, max_tokens=spec.tokens))
    if name == "minimax":
        assert options == {
            "response_format": {"type": "json_object"},
            "max_completion_tokens": 2048,
            "reasoning_effort": "low",
        }
    elif name in ("qwen", "deepseek"):
        assert options["response_format"] == {"type": "json_object"}
        if name == "deepseek":
            assert options["extra_body"]["thinking"]["type"] == "disabled"
    else:
        assert options == {"max_tokens": spec.tokens}


def test_unrecognized_provider_never_falls_back():
    with pytest.raises(ValueError):
        select_provider({"AGENT_PROVIDER": "invalid"})


@pytest.mark.parametrize(
    "text,n", [("十二位", 12), ("三个人", 3), ("两位", 2), ("我们俩", 2), ("21人", 21), ("多少钱", None)]
)
def test_party_size(text, n):
    assert count(text) == n


@pytest.mark.parametrize(
    "text",
    ["周日还有位吗", "周末有空位吗", "还剩几个名额", "预约取消能退多少钱", "停车在哪", "周日有折扣吗", "运费多少"],
)
def test_no_answer_for_unavailable_business_facts(agent, text):
    decision = ask(agent, text)
    assert decision.mode == "missing" and not decision.sources and "确认" in decision.reply
    assert not any(word in decision.reply for word in ("168", "下午", "地铁", "烧制"))


def test_question_rewrite_isolated_and_bounded(agent):
    ask(agent, "周末有课吗？")
    assert ask(agent, "那它多久？", "陈屿").mode == "clarify"
    result = ask(agent, "那它多久？")
    assert result.sources == ["课程时长"] and "小时" in result.reply and "手捏陶" in result.query
    ask(agent, "作品能快递吗")
    assert ask(agent, "那它多久？").sources == ["作品烧制周期"]
    assert ask(agent, "我不是问价格，我问怎么坐地铁去").sources == ["到店路线"]
    assert ask(agent, "怎么预约").sources == ["课程预约"]


def test_multi_intent_and_computation(agent):
    first = ask(agent, "3 人一共多少钱，地铁哪站下？")
    assert "504" in first.reply and "青禾站" in first.reply
    assert set(first.sources) == {"课程费用", "到店路线"}
    assert "336" in ask(agent, "那两个人呢？").reply
    assert "168" in ask(agent, "那人均多少？").reply
    assert "336" not in ask(agent, "两个人每人多少钱？").reply
    assert ask(agent, "这费用都包含什么？").sources == ["费用包含项目"]


def test_invalid_knowledge_rejected(tmp_path):
    kb = tmp_path / "kb.json"
    row = {"title": "测试", "keywords": ["测试"], "answer": "测试"}
    for invalid in ([row, row], [{**row, "duration": "不存在"}], [{**row, "unit_price": -1}]):
        kb.write_text(json.dumps(invalid))
        with pytest.raises(ValueError):
            knowledge(kb)


def cloud_fixture(agent, *results):
    model = LanguageModel(agent.cfg)
    model.client = Mock()
    agent.generate = model

    def completion(content):
        return SimpleNamespace(
            choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content=content))]
        )

    create = model.client.chat.completions.create
    create.side_effect = [completion(x) for x in results]
    return create


PRICE = '{"mode":"answer","query":"两人参加体验课合计多少元？","titles":["课程费用"]}'


def test_two_stage_retrieval_only_sends_selected_rows(agent):
    ask(agent, "怎么坐地铁过去", "陈屿")
    ask(agent, "多少钱")
    fence = chr(96) * 3
    create = cloud_fixture(agent, PRICE, fence + 'json\n{"intent":"报价","reply":"一共 336 元。"}\n' + fence)
    decision = ask(agent, "我俩呢？")
    assert "336" in decision.reply
    planning, answer = [json.loads(call.kwargs["messages"][1]["content"]) for call in create.call_args_list]
    assert planning["历史"][0][0] == "多少钱" and "青禾站" not in str(planning)
    assert list(answer["资料"]) == ["课程费用"] and "336" in answer["核算"]
    assert decision.query == answer["独立问题"]


def test_missing_title_or_false_price_not_sent(agent):
    cloud_fixture(agent, '{"mode":"answer","query":"价格？","titles":["伪造来源"]}')
    with pytest.raises(ModelError):
        ask(agent, "多少钱？")
    assert agent.memory.context("林晓", 5) == ({}, [])
    cloud_fixture(agent, PRICE, '{"intent":"报价","reply":"特价 99 元。"}')
    decision = ask(agent, "两个人多少钱？")
    assert decision.status == "review" and "99元" in decision.intent
    assert "99" not in decision.reply and "确认" in decision.reply
    # Clearing AGENT_HANDOFF_REPLY keeps review silent
    agent.cfg = replace(agent.cfg, handoff_reply="")
    cloud_fixture(agent, PRICE, '{"intent":"报价","reply":"特价 88 元。"}')
    silent = ask(agent, "三个人多少钱？")
    assert silent.status == "review" and not silent.reply


def test_availability_never_uses_external_call(agent):
    model = LanguageModel(agent.cfg)
    model.client = Mock()
    agent.generate = model
    assert ask(agent, "周六还有位吗？").mode == "missing"
    model.client.chat.completions.create.assert_not_called()


def test_one_repair_for_invalid_catalog_selection(agent):
    create = cloud_fixture(
        agent,
        '{"mode":"answer","query":"价格？","titles":["未知标题"]}',
        PRICE,
        '{"intent":"报价","reply":"两人一共 336 元。"}',
    )
    decision = ask(agent, "我们俩一共多少钱？")
    assert decision.calls == create.call_count == 3
    assert decision.sources == ["课程费用"] and "336" in decision.reply


def test_never_repeat_generation_or_leak_unrelated_answers(agent):
    ask(agent, "请问地铁怎么走？")
    create = cloud_fixture(agent, PRICE, '{"reply":"无意图"}')
    with pytest.raises(ModelError):
        ask(agent, "我们俩多少钱？")
    assert create.call_count == 2
    answer = json.loads(create.call_args.kwargs["messages"][1]["content"])
    assert answer["历史"] == [] and "青禾站" not in str(answer)


def test_equivalent_lead_time_and_range_but_not_wrong_units(agent):
    assert measurements("至少提前一天") == measurements("至少提前 1 天")
    assert measurements("10-14天") == measurements("十到十四天") == {("10", "天"), ("14", "天")}
    assert measurements("两小时") != measurements("2天")
    assert measurements("三天") != measurements("提前一天")
    plan = '{"mode":"answer","query":"改期要提前多久？","titles":["课程改期"]}'
    cloud_fixture(agent, plan, '{"intent":"改期","reply":"请提前至少 1 天联系老师。"}')
    assert ask(agent, "换时间提前多久说？").status == "demo"
    cloud_fixture(agent, plan, '{"intent":"改期","reply":"提前 1 小时就可以。"}')
    assert ask(agent, "改期要提前多久？").status == "review"


def test_time_reference_is_not_shifted_to_after_completion(agent):
    create = cloud_fixture(agent, '{"mode":"answer","query":"烧好后需要等多久？","titles":["作品烧制周期"]}')
    result = ask(agent, "杯子做完还得等多久才能取？")
    assert create.call_count == 1 and result.verbatim
    assert "从制作到烧好" in result.query and "制作完成到烧好" in result.reply
    assert "烧好后还" not in result.reply
    assert ask(agent, "已经烧好后还要等多久？").mode == "missing"


def test_booking_does_not_promise_to_submit_a_request(agent):
    create = cloud_fixture(agent, '{"mode":"answer","query":"怎么预约？","titles":["课程预约"]}')
    result = ask(agent, "怎么预约体验课？")
    assert result.verbatim and create.call_count == 1
    assert "日期和人数" in result.reply and "由老师确认" in result.reply
    assert "提交" not in result.reply


def test_missing_facts_do_not_misroute_to_seat_availability(agent):
    parking = ask(agent, "停车位在哪？")
    assert parking.mode == "missing" and "确认" in parking.reply
    assert "余位" not in parking.reply and "名额" not in parking.reply
    discount = ask(agent, "两位能打折吗？")
    assert discount.mode == "missing" and "确认" in discount.reply
    assert "余位" not in discount.reply and "名额" not in discount.reply


def test_multi_course_pricing_and_duration_isolation(agent):
    r1 = ask(agent, "拉坯体验课多少钱？")
    assert r1.sources == ["拉坯体验课"] and "228" in r1.reply and "168" not in r1.reply
    r2 = ask(agent, "那我们三个人一共多少？")
    assert r2.sources == ["拉坯体验课"] and "684" in r2.reply and "504" not in r2.reply
    r3 = ask(agent, "那它要上多久？")
    assert r3.sources == ["拉坯课时长"] and "2.5" in r3.reply

    c1 = ask(agent, "釉下彩绘课我们俩一共多少钱？", "陈屿")
    assert c1.sources == ["釉下彩绘课"] and "256" in c1.reply
    c2 = ask(agent, "那要上多久？", "陈屿")
    assert c2.sources == ["釉下彩绘时长"] and "1.5" in c2.reply


def test_negated_weekday_premise_and_store_hours_distinction(agent):
    neg = ask(agent, "我工作日没空，周六下午有课吗？")
    assert neg.mode == "answer" and neg.sources == ["周末陶艺课"] and "下午 2 点" in neg.reply
    hours = ask(agent, "你们周几休息，几点关门？")
    assert hours.mode == "answer" and hours.sources == ["营业时间"] and "19:00" in hours.reply
    assert "下午 2 点" not in hours.reply
    storage = ask(agent, "作品烧好了没空去拿能保管多久？烧裂了怎么办？")
    assert storage.sources == ["作品保管与开裂说明"] and storage.verbatim and "30 天" in storage.reply


def test_count_and_measurements_edge_cases():
    assert count("我和朋友一起去") == 2
    assert count("一家三口") == 3
    assert count("第二位老师") is None
    assert measurements("周六和周日这两天都有课") == set()
    assert measurements("两个半小时") == {("2.5", "小时")}
    assert measurements("一个半小时") == {("1.5", "小时")}
    assert measurements("6 岁以上") == {("6", "岁")}


def test_qwen_chat_misclassification_recovers_kb_and_avoids_extra_retry(agent):
    # 1. Planner mistakenly returns mode="chat" + titles=[] for a course inquiry -> recovered via KB (2 calls total)
    create = cloud_fixture(
        agent,
        '{"mode":"chat","query":"你们有什么课程？","titles":[]}',
        '{"intent":"课程介绍","reply":"我们有手捏陶、拉坯和釉下彩绘三门体验课，都适合零基础。"}',
    )
    decision = ask(agent, "你们有什么课程？")
    assert decision.mode == "answer" and decision.sources == ["零基础与课程区别"]
    assert decision.status == "demo" and decision.calls == create.call_count == 2

    # 2. Planner returns valid title with mode="chat" or question value instead of title key -> normalized without retry
    create2 = cloud_fixture(
        agent,
        '{"mode":"chat","query":"体验课多少钱？","titles":["手捏陶体验课每人多少钱"]}',
        '{"intent":"报价","reply":"手捏陶体验课每人 168 元。"}',
    )
    decision2 = ask(agent, "体验课多少钱？")
    assert decision2.mode == "answer" and decision2.sources == ["课程费用"]
    assert decision2.status == "demo" and decision2.calls == create2.call_count == 2

    # 3. Custom uploaded KB also recovers when planner returns chat on a general course question
    agent.rows = [
        {"title": "少儿编程课程", "keywords": ["编程", "Scratch"], "answer": "适合 6 岁以上，每周六上午开课。"},
        {"title": "机器人课程", "keywords": ["机器人", "乐高"], "answer": "每周日下午开课。"},
    ]
    create3 = cloud_fixture(
        agent,
        '{"mode":"chat","query":"有哪些课程？","titles":[]}',
        '{"intent":"课程介绍","reply":"目前有少儿编程课程和机器人课程。"}',
    )
    decision3 = ask(agent, "你们都有哪些课程？")
    assert decision3.mode == "answer" and set(decision3.sources) == {"少儿编程课程", "机器人课程"}
    assert decision3.status == "demo" and decision3.calls == create3.call_count == 2

    # 4. Pure greeting stays chat and does not falsely pull KB entries
    create4 = cloud_fixture(
        agent,
        '{"mode":"chat","query":"你好","titles":[]}',
        '{"intent":"问候","reply":"你好呀！有什么可以帮你的吗？"}',
    )
    decision4 = ask(agent, "你好")
    assert decision4.mode == "chat" and not decision4.sources and decision4.status == "demo"


def test_natural_name_memory_and_history_recall_not_blocked(agent):
    from src.agent.memory import learn

    # Flexible Chinese name/preference learning without false positives on questions
    assert learn("以后要叫我小满") == {"称呼": "小满"}
    assert learn("以后记得叫我小满吧") == {"称呼": "小满"}
    assert learn("直接喊我小满就好") == {"称呼": "小满"}
    assert learn("以后要叫我小满，周末有什么课？") == {"称呼": "小满"}
    assert learn("我叫什么名字？") == {}
    assert learn("你记得我刚才问了什么吗？") == {}

    # Turn 1: Save name ("以后要叫我小满") -> stays in chat mode, 1 LLM call, remembers 称呼=小满
    c1 = cloud_fixture(agent, '{"intent":"记住称呼","reply":"好呀小满，我记住啦！"}')
    d1 = ask(agent, "以后要叫我小满")
    assert d1.status == "demo" and d1.facts.get("称呼") == "小满" and c1.call_count == 1

    # Turn 2: Business question receives 记忆={"称呼":"小满"} alongside retrieved KB
    c2 = cloud_fixture(
        agent,
        '{"mode":"answer","query":"体验课多少钱？","titles":["课程费用"]}',
        '{"intent":"报价","reply":"小满，手捏陶体验课每人 168 元～"}',
    )
    d2 = ask(agent, "体验课多少钱？")
    assert d2.status == "demo" and "168" in d2.reply
    gen_payload = json.loads(c2.call_args_list[1].kwargs["messages"][1]["content"])
    assert gen_payload["记忆"] == {"称呼": "小满"}

    # Turn 3: Asking "我刚才问了什么课程和价格？" recalls history in 1 call & is NOT falsely blocked by 事实需复核
    c3 = cloud_fixture(
        agent,
        '{"intent":"回忆对话","reply":"小满，你刚才问了体验课多少钱，我回复你每人 168 元～"}',
    )
    d3 = ask(agent, "我刚才问了什么课程和价格？")
    assert d3.status == "demo" and d3.mode == "chat" and "168" in d3.reply and c3.call_count == 1
    recall_payload = json.loads(c3.call_args_list[0].kwargs["messages"][1]["content"])
    assert recall_payload["记忆"] == {"称呼": "小满"}
    assert any("体验课多少钱" in q for q, _ in recall_payload["历史"])

    # Offline mode also answers "刚才问了什么" naturally
    agent.generate = offline
    d4 = ask(agent, "我刚才问了什么问题？")
    assert d4.status == "demo" and "小满" in d4.reply and "体验课多少钱" in d4.reply


def test_soft_consultative_questions_get_warm_guidance_while_hard_facts_stay_guarded(agent):
    # 1. Soft consultative question ("情侣约会适合来玩吗？") even if planner picks missing -> upgraded to consult
    c1 = cloud_fixture(
        agent,
        '{"mode":"missing","query":"情侣约会去玩合适吗？","titles":[]}',
        '{"intent":"场景咨询","reply":"非常适合情侣一起来体验呀，动手做完还能互相送给对方留作纪念！想了解周末陶艺课、拉坯体验课或釉下彩绘课都可以问我～"}',
    )
    d1 = ask(agent, "情侣约会去玩合适吗？")
    assert d1.status == "demo" and d1.mode == "consult" and "情侣" in d1.reply
    gen_payload = json.loads(c1.call_args_list[1].kwargs["messages"][1]["content"])
    assert "周末陶艺课" in gen_payload["可咨询主题"]

    # 2. Planner directly returning consult works identically, AND hallucinated prices during consult are STILL blocked!
    cloud_fixture(
        agent,
        '{"mode":"consult","query":"送女朋友生日礼物怎么选？","titles":[]}',
        '{"intent":"推荐建议","reply":"推荐双人套餐只要 199 元，已帮你留好位！"}',
    )
    d2 = ask(agent, "送女朋友生日礼物选哪种好？")
    assert d2.status == "review" and "199元" in d2.intent and "199" not in d2.reply

    # 3. Hard missing facts (parking / discounts / seat availability / weather) NEVER get upgraded to consult
    c3 = cloud_fixture(agent, '{"mode":"missing","query":"今天能开专票吗？","titles":[]}')
    d3 = ask(agent, "今天能开专票吗？")
    assert d3.mode == "missing" and "确认" in d3.reply and c3.call_count == 1

