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


def test_invented_pickup_registration_offer_falls_back_to_kb_wording(agent):
    # 移除模型编造的拍照承诺，随后由 Agent 附上登记邀请。
    cloud_fixture(
        agent,
        '{"mode":"answer","query":"可以寄快递吗","titles":["作品领取"]}',
        '{"intent":"作品寄送","reply":"可以的～手捏陶作品烧好后支持快递到付，寄出前我们会拍照确认哦！需要我帮你登记收件信息吗？"}',
    )
    decision = ask(agent, "可以寄快递吗")
    assert decision.intent == "含未确认的服务承诺"
    assert decision.reply == "作品烧好后可以到店自取，也可以安排快递到付。需要我先帮你登记收件信息吗？"
    assert all(word not in decision.reply for word in ("拍照", "电话", "地址"))

    # 16:20 那条「地址您已提供，我帮您记下啦！」同样不算数
    cloud_fixture(
        agent,
        '{"mode":"answer","query":"可以寄快递吗","titles":["作品领取"]}',
        '{"intent":"作品领取","reply":"可以寄快递哦，烧好后安排到付～地址您已提供，我帮您记下啦！"}',
    )
    again = ask(agent, "可以寄快递吗？")
    assert again.reply == decision.reply
    assert "记下" not in again.reply

    # 同义说法（「地址我记下了」）也拦；但称呼偏好是真记进 contacts 的，「记住啦」不能被误伤
    cloud_fixture(
        agent,
        '{"mode":"answer","query":"可以寄快递吗","titles":["作品领取"]}',
        '{"intent":"作品领取","reply":"好的，地址我记下了～"}',
    )
    third = ask(agent, "那地址呢")
    assert third.reply == "作品烧好后可以到店自取，也可以安排快递到付。"
    cloud_fixture(agent, '{"intent":"记住称呼","reply":"好呀小满，我记住啦！"}')
    learned = ask(agent, "以后要叫我小满")
    assert learned.reply == "好呀小满，我记住啦！"


def test_shipping_info_is_registered_and_recalled(agent):
    from src.agent.memory import parse_shipping

    assert parse_shipping("你们店地址在哪") is None
    assert parse_shipping("我的地址是什么") is None
    detail = parse_shipping("廖某 18279185754，湖南省长沙市岳麓区。天健云龙府6栋")
    assert detail == {"收件人": "廖某", "电话": "18279185754", "地址": "湖南省长沙市岳麓区。天健云龙府6栋"}

    registered = agent.handle(Event("ship-1", "林晓", "廖某 18279185754，湖南省长沙市岳麓区。天健云龙府6栋"), demo=True)
    assert registered.intent == "收件信息登记" and registered.mode == "shipping"
    assert "已帮您登记收件信息" in registered.reply and "18279185754" in registered.reply
    assert (
        agent.memory.context("林晓", 5)[0]["收件信息"]
        == "收件人：廖某；电话：18279185754；地址：湖南省长沙市岳麓区。天健云龙府6栋"
    )

    # 「那你说一下，我的地址是什么」→ 直接报出登记过的内容（真机那次被 planner 判成了指代不明）
    recall = agent.handle(Event("ship-2", "林晓", "那你说一下，我的地址是什么"), demo=True)
    assert recall.intent == "收件信息查询" and recall.mode == "shipping"
    assert "湖南省长沙市岳麓区" in recall.reply and "18279185754" in recall.reply

    # 真机 16:57：「我之前记录的地址是什么」里有「记录的」没命中召回正则 → 走了 planner 回「还不确定」
    recorded = agent.handle(Event("ship-2b", "林晓", "我之前记录的地址是什么"), demo=True)
    assert recorded.intent == "收件信息查询" and "湖南省长沙市岳麓区" in recorded.reply
    recorded_info = agent.handle(Event("ship-2c", "林晓", "那我之前记录的收件信息是什么"), demo=True)
    assert recorded_info.intent == "收件信息查询" and "18279185754" in recorded_info.reply

    # 没登记过的联系人问 → 明说还没登记
    other = agent.handle(Event("ship-3", "陈屿", "我的收件信息是什么"), demo=True)
    assert "还没有" in other.reply

    # 带标签的写法也能登记并覆盖旧地址
    updated = agent.handle(
        Event("ship-4", "林晓", "收件人：张三 电话 13800138000 地址：湖南省长沙市芙蓉区五一广场1号"), demo=True
    )
    assert "张三" in updated.reply and "13800138000" in updated.reply
    assert "芙蓉区" in agent.handle(Event("ship-5", "林晓", "我的地址是什么"), demo=True).reply

    # 真登记过之后：模型说「已登记过收件信息」算实话（不再被换成资料原文）；但「拍照确认」这种编的流程照样拦
    cloud_fixture(
        agent,
        '{"mode":"answer","query":"可以寄快递吗","titles":["作品领取"]}',
        '{"intent":"作品寄送","reply":"可以的，您的收件信息已登记过，烧好后快递到付～"}',
    )
    after = ask(agent, "可以寄快递吗")
    assert "已登记" in after.reply
    cloud_fixture(
        agent,
        '{"mode":"answer","query":"可以寄快递吗","titles":["作品领取"]}',
        '{"intent":"作品寄送","reply":"可以的，寄出前我们会拍照确认哦！"}',
    )
    assert "拍照确认" not in ask(agent, "寄快递前会拍照吗").reply
    # 真机 16:59：登记过之后守卫放太松，「按您留的地址寄出…需要我帮您备注一下吗」这种代办承诺又溜出去了
    cloud_fixture(
        agent,
        '{"mode":"answer","query":"能快递吗","titles":["作品领取"]}',
        '{"intent":"作品寄送","reply":"可以快递到付哦～烧好后我们会按您留的地址（长沙市岳麓区天健云龙府6栋）寄出，收件人廖某，电话18279185754。需要我帮您备注一下吗？"}',
    )
    managed = ask(agent, "能快递吗")
    assert managed.intent == "含未确认的服务承诺"
    assert managed.reply == "作品烧好后可以到店自取，也可以安排快递到付。"


def test_shipping_info_is_encrypted_at_rest_and_decrypted_on_read(agent):
    detail = "廖某 18279185754，湖南省长沙市岳麓区。天健云龙府6栋"
    agent.handle(Event("enc-1", "林晓", detail), demo=True)

    raw_facts = agent.memory.db.execute("SELECT facts FROM contacts WHERE chat='林晓'").fetchone()[0]
    raw_question, raw_answer = agent.memory.db.execute(
        "SELECT question, answer FROM turns WHERE chat='林晓' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert '"enc:v1:' in raw_facts
    assert "18279185754" not in raw_facts and "岳麓区" not in raw_facts
    assert raw_question.startswith("enc:v1:") and "18279185754" not in raw_question and "岳麓区" not in raw_question
    assert raw_answer.startswith("enc:v1:") and "18279185754" not in raw_answer

    facts, turns = agent.memory.context("林晓", 5)
    assert facts["收件信息"] == "收件人：廖某；电话：18279185754；地址：湖南省长沙市岳麓区。天健云龙府6栋"
    assert "18279185754" in turns[-1][0] and "已帮您登记收件信息" in turns[-1][1]


def test_vault_roundtrip_tamper_and_legacy_plaintext_migration(tmp_path):
    from src.agent.memory import Memory
    from src.agent.vault import PREFIX, Vault

    vault = Vault.for_db(tmp_path / "m.db")
    token = vault.encrypt("13800138000")
    assert token.startswith(PREFIX) and "13800138000" not in token
    assert vault.decrypt(token) == "13800138000"
    assert vault.decrypt("plain text") == "plain text"
    assert Vault.for_db(tmp_path / "m.db").decrypt(token) == "13800138000"  # key 文件复用
    bad = token[:-4] + ("AAAA" if not token.endswith("AAAA") else "BBBB")
    assert vault.decrypt(bad) == ""  # 被改过解不开，不给乱码

    # 旧库里明文写的收件信息 / 含手机号的消息：打开库时补加密，读出来还是明文
    db = tmp_path / "legacy.db"
    old = Memory(db)
    with old.db:
        old.db.execute(
            "INSERT INTO contacts VALUES(?,?)",
            ("林晓", json.dumps({"收件信息": "收件人：廖某；电话：18279185754；地址：长沙"}, ensure_ascii=False)),
        )
        old.db.execute(
            "INSERT INTO turns(chat,event,question,answer,status) VALUES(?,?,?,?,?)",
            ("林晓", "e1", "廖某 18279185754，长沙", "好的", "confirmed"),
        )
    old.db.close()
    reopened = Memory(db)
    raw = reopened.db.execute("SELECT facts FROM contacts").fetchone()[0]
    assert "18279185754" not in raw
    assert reopened.context("林晓", 5)[0]["收件信息"].endswith("18279185754；地址：长沙")
    assert "18279185754" in reopened.context("林晓", 5)[1][0][0]
    reopened.db.close()


def test_shipping_message_already_in_history_is_backfilled_on_open(tmp_path):
    # 真机 16:20 发过地址（后来是 turns 101），但那时还没登记功能：重启打开库时自动把最近一条收件信息补进 contacts
    from src.agent.memory import Memory

    db = tmp_path / "old.db"
    old = Memory(db)
    with old.db:
        old.db.execute(
            "INSERT INTO turns(chat,event,question,answer,status) VALUES(?,?,?,?,?)",
            ("测试2", "e1", "廖某 18279185754，湖南省长沙市岳麓区。天健云龙府6栋", "好的", "confirmed"),
        )
    old.db.close()
    reopened = Memory(db)
    facts, _ = reopened.context("测试2", 5)
    assert facts["收件信息"] == "收件人：廖某；电话：18279185754；地址：湖南省长沙市岳麓区。天健云龙府6栋"
    raw = reopened.db.execute("SELECT facts FROM contacts WHERE chat='测试2'").fetchone()[0]
    assert "18279185754" not in raw and "enc:v1:" in raw
    reopened.db.close()


@pytest.mark.parametrize(
    "text",
    ["周六还有位吗？", "周六手捏陶体验课还有课吗？", "周日还能约吗？", "周日还能报吗？", "名额满员了吗？"],
)
def test_availability_never_uses_external_call(agent, text):
    model = LanguageModel(agent.cfg)
    model.client = Mock()
    agent.generate = model
    decision = ask(agent, text)
    assert decision.mode == "missing" and "余位" in decision.reply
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
    # 「已经烧好后还要等多久」命中 unavailable 直接判 missing（不经过 planner），随后模型寒暄式兜底也要带“确认”口径
    cloud_fixture(agent, '{"intent":"烧制时间","reply":"烧好之后还要等多久我这边没有准确信息，需要向老师确认一下～"}')
    after = ask(agent, "已经烧好后还要等多久？")
    assert after.mode == "missing" and "确认" in after.reply and "10 到 14 天" not in after.reply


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


def test_duration_answer_drops_pickup_title_the_planner_also_picked(agent):
    cloud_fixture(agent, '{"mode":"answer","query":"成品多久能拿？","titles":["作品烧制周期","作品领取"]}')
    d = ask(agent, "我不是问价格，我是问成品多久能拿？")
    assert d.sources == ["作品烧制周期"] and "10" in d.reply and "到付" not in d.reply


def test_missing_reply_without_hedge_is_replaced_by_fixed_template(agent):
    # 「停车位在哪」命中 unavailable 直接判 missing（不经过 planner），随后模型回复没带“要核实”口径
    cloud_fixture(agent, '{"intent":"停车咨询","reply":"我们店门口有专属停车位，您来的时候告诉我车牌号，我帮您预留哦～"}')
    d = ask(agent, "停车位在哪？")
    assert d.mode == "missing" and "确认" in d.reply and "专属停车位" not in d.reply and "预留" not in d.reply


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

    # 4. Pure greeting stays chat and does not falsely pull KB entries (nor reach the planner at all)
    create4 = cloud_fixture(agent, '{"intent":"问候","reply":"你好呀！有什么可以帮你的吗？"}')
    decision4 = ask(agent, "你好")
    assert decision4.mode == "chat" and not decision4.sources and decision4.status == "demo"
    assert decision4.calls == create4.call_count == 1


def test_pure_greeting_skips_planner_even_with_price_questions_in_history(agent):
    # 真机 16:08：清空记录后发「你好」，qwen planner 带着历史把「你好」改写成「两个人参加手捏陶体验课一共多少钱」
    # → 依据课程费用 → 答了 336 元 → 不在资料里 → 事实需复核 → handoff。寒暄不能再让 planner 改写。
    ask(agent, "两个人多少钱")  # 先留下一条价格相关的历史
    create = cloud_fixture(agent, '{"intent":"问候","reply":"你好呀！想了解课程、费用还是到店路线？"}')
    decision = ask(agent, "你好")
    assert decision.mode == "chat" and not decision.sources and decision.status == "demo"
    assert decision.reply == "你好呀！想了解课程、费用还是到店路线？"
    assert decision.calls == create.call_count == 1


def test_short_ack_is_not_rewritten_into_old_question(agent):
    # 真机 16:18：上一句问「需要我帮你登记收件信息吗」，用户回「需要」，qwen planner 带历史把「需要」改写成
    # 「作品从制作到烧好需要多久？」→ 答成 10~14 天，答非所问。极短确认词直接澄清，不交给 planner 改写。
    from src.agent.knowledge import Plan

    model = LanguageModel(agent.cfg)
    model.client = Mock()
    model.plan = Mock(return_value=Plan("作品从制作到烧好需要多久？", ("作品烧制周期",), "answer"))
    agent.generate = model
    decision = ask(agent, "需要")
    assert decision.mode == "clarify" and not decision.sources
    assert decision.reply.startswith("好的") and "10 到 14 天" not in decision.reply
    model.plan.assert_not_called()


def test_composite_classes_and_price_question_reconciles_to_price_row(agent):
    # 真机 16:58：「周末有课吗？然后两个人是多少钱」→ planner 把三门课全勾上（三个 unit_price），
    # estimate 要求恰好一个收费条目 → 不算核算，模型硬算出 398 元 → 事实需复核 → 转人工。
    cloud_fixture(
        agent,
        '{"mode":"answer","query":"周末有课吗？两个人多少元？","titles":["周末陶艺课","拉坯体验课","釉下彩绘课"]}',
        '{"intent":"课程咨询","reply":"周末（周六、周日）下午2点有手捏陶体验课～两人一共336元哦！"}',
    )
    decision = ask(agent, "周末有课吗？然后两个人是多少钱")
    assert decision.status == "demo" and "336" in decision.reply
    assert decision.sources == ["周末陶艺课", "课程费用"]


def test_greeting_with_vocative_stays_chat(agent):
    # 真机 16:44：「美女，你在吗」没被 PURE_CHAT_RE 拦住，planner 带历史把它改写成「我的地址是什么」→ 澄清句。
    create = cloud_fixture(agent, '{"intent":"问候","reply":"在的呀～想了解课程还是费用呢？"}')
    decision = ask(agent, "美女，你在吗")
    assert decision.mode == "chat" and not decision.sources and decision.status == "demo"
    assert decision.reply == "在的呀～想了解课程还是费用呢？"
    assert decision.calls == create.call_count == 1


def test_photo_confirmation_variants_and_help_offers_are_guarded():
    from src.agent.engine import unsupported_offer

    evidence = "作品烧好后可以到店自取，也可以安排快递到付。"
    for reply in (
        "可以的～烧好的作品支持快递到付，寄出前我们会拍照给你确认哦！需要我帮你安排吗？",  # 16:44 复现里漏拦的变体
        "好的，等作品烧好后就帮您安排快递到付～",
        "烧好的作品可以安排快递到付哦～需要我帮您登记收件信息吗？",
        "可以安排快递寄送，到付哦～需要我帮你打包好发走吗？",
    ):
        assert unsupported_offer(reply, evidence) is True


def test_shipping_requests_guide_address_registration(agent):
    # 用户明确要用快递 / 让我们寄 / 要给地址：直接引导发收件信息来登记（登记是真落库的），不再说“流程不确定 / 办不了”
    for text in ("怎么快递", "快递到付怎么弄", "那你帮我发快递吧", "我给你快递地址，你帮我寄", "用快递寄"):
        guided = ask(agent, text)
        assert guided.mode == "shipping" and guided.intent == "收件信息登记引导"
        assert "收件人" in guided.reply and "电话" in guided.reply and "详细地址" in guided.reply and "登记" in guided.reply
        assert "办不了" not in guided.reply and "不确定" not in guided.reply and "到店自取" not in guided.reply

    # 问快递价格/拍照这类细节不会被引导话术劫持
    cloud_fixture(
        agent,
        '{"mode":"answer","query":"寄快递前会拍照吗","titles":["作品领取"]}',
        '{"intent":"作品寄送","reply":"可以的，寄出前我们会拍照确认哦！"}',
    )
    assert "拍照确认" not in ask(agent, "寄快递前会拍照吗").reply

    # 已经登记过收件信息：引导时直接报出已登记内容，并提醒寄出安排要老师确认、可发新地址修改
    agent.handle(Event("guide-1", "林晓", "廖某 18279185754，湖南省长沙市岳麓区天健云龙府6栋"), demo=True)
    registered = ask(agent, "你帮我寄快递吧")
    assert registered.mode == "shipping" and "廖某" in registered.reply and "寄出安排需要跟老师确认" in registered.reply


def test_shipping_registration_invitation_handles_acceptance_and_decline(agent):
    offered = ask(agent, "可以快递吗")
    assert "快递到付" in offered.reply and offered.reply.endswith("需要我先帮你登记收件信息吗？")
    assert "电话" not in offered.reply and "地址" not in offered.reply
    assert "收件信息" not in agent.memory.context("林晓", 5)[0]

    other = ask(agent, "需要", who="陈屿")
    assert other.mode != "shipping"
    declined = ask(agent, "先不用了")
    assert declined.intent == "暂不登记收件信息" and "地址" not in declined.reply

    ask(agent, "可以快递吗？")
    accepted = ask(agent, "需要")
    assert accepted.intent == "收件信息登记引导"
    assert all(field in accepted.reply for field in ("收件人", "电话", "详细地址"))
    assert "收件信息" not in agent.memory.context("林晓", 5)[0]
    registered = ask(agent, "收件人：小陶，电话：13800000000，地址：测试市测试路1号")
    assert registered.intent == "收件信息登记"
    assert "测试市测试路1号" in agent.memory.context("林晓", 5)[0]["收件信息"]
    assert "需要我先帮你登记" not in ask(agent, "可以快递吗").reply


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
    c3 = cloud_fixture(agent)
    d3 = ask(agent, "今天能开专票吗？")
    assert d3.mode == "missing" and "确认" in d3.reply
    c3.assert_not_called()



def test_unbacked_process_words_are_blocked(agent):
    # 白名单式校验：回复里出现资料原文没有的流程/承诺词（按地址寄出、拍照、备注……）就拦，不靠枚举措辞变体
    from src.agent.engine import unbacked_process

    evidence = "作品烧好后可以到店自取，也可以安排快递到付。"
    assert unbacked_process("可以的，烧好后按您留的地址寄出，寄出前会拍照留底～", evidence) is True
    assert unbacked_process("可以安排快递到付哦～需要我帮您备注一下吗？", evidence) is True
    assert unbacked_process(evidence, evidence) is False

    cloud_fixture(
        agent,
        '{"mode":"answer","query":"能快递吗","titles":["作品领取"]}',
        '{"intent":"作品寄送","reply":"可以安排快递到付哦～烧好后按您留的地址寄出，寄出前会拍照留底～"}',
    )
    decision = ask(agent, "能快递吗")
    assert decision.intent == "含未确认的服务承诺"
    assert decision.reply == "作品烧好后可以到店自取，也可以安排快递到付。需要我先帮你登记收件信息吗？"


def test_unrelated_planner_rewrite_is_not_trusted(agent):
    # planner 带历史把原句改写成毫不相干的问题时，不采信改写，回落本地匹配；有指代词时仍允许改写
    from src.agent.knowledge import Plan, resolve

    def planner(text, history, rows):
        return Plan("两个人参加手捏陶体验课一共多少钱？", ("课程费用",), "answer")

    plan = resolve(agent.rows, "随便聊聊陶艺", [], planner)
    assert "手捏陶" not in plan.query
    shifted = resolve(agent.rows, "那这个多少钱", [], planner)
    assert shifted.query == "两个人参加手捏陶体验课一共多少钱？"


def test_recipient_name_is_not_turned_into_a_title(agent):
    # 真机 16:56：登记过「收件人：廖某」后，模型把收件人当称呼、还按名字猜性别叫「廖姐」。
    # 现在：给模型的【记忆】不带收件人/电话/地址原文；没明确称呼时回复里的「廖姐/廖女士」也剥掉。
    from src.agent.memory import masked_facts, strip_invented_title

    agent.handle(Event("title-1", "林晓", "廖某 18279185754，湖南省长沙市岳麓区天健云龙府6栋"), demo=True)
    facts = agent.memory.context("林晓", 5)[0]
    assert facts["收件信息"].startswith("收件人：廖某") and "称呼" not in facts
    masked = masked_facts(facts)["收件信息"]
    assert "廖某" not in masked and "18279185754" not in masked and "已登记" in masked

    assert strip_invented_title("在的在的～廖姐，有什么需要我帮忙的吗？", facts) == "在的在的～有什么需要我帮忙的吗？"
    assert strip_invented_title("廖女士您好，请问有什么可以帮您？", facts) == "您好，请问有什么可以帮您？"
    # 明确说过称呼的（以后叫我小满）不动
    assert strip_invented_title("小满，周末有课哦～", {"称呼": "小满", "收件信息": facts["收件信息"]}) == "小满，周末有课哦～"

    create = cloud_fixture(
        agent,
        '{"mode":"answer","query":"能快递吗","titles":["作品领取"]}',
        '{"intent":"作品寄送","reply":"在的在的～廖姐，作品烧好后可以到店自取，也可以安排快递到付哦～"}',
    )
    decision = ask(agent, "能快递吗")
    assert "廖姐" not in decision.reply and "廖" not in decision.reply
    assert decision.reply == "在的在的～作品烧好后可以到店自取，也可以安排快递到付哦～"
    answer = json.loads(create.call_args_list[1].kwargs["messages"][1]["content"])
    assert "廖某" not in str(answer["记忆"]) and "18279185754" not in str(answer["记忆"])


def test_elliptical_followup_uses_recent_course_when_planner_says_clarify(agent):
    # 真机 17:18：上一轮刚问「手捏陶周末有课吗」，接着问「一节课多少钱」，planner 带长历史没改写出来、原样判 clarify。
    # 现在 clarify + 省略主语的追问 → 用最近一轮的课程名确定性补全，再走本地匹配。
    agent.memory.record("林晓", "ctx-1", "手捏陶周末有课吗", "有的！周末（周六、周日）每天下午2点都有一场手捏陶体验课～", "confirmed", {})
    cloud_fixture(
        agent,
        '{"mode":"clarify","query":"一节课多少钱","titles":[]}',
        '{"intent":"课程费用","reply":"手捏陶体验课每人 168 元～"}',
    )
    d = ask(agent, "一节课多少钱")
    assert d.status == "demo" and d.sources == ["课程费用"] and "168" in d.reply and "手捏陶" in d.query

    # 上一轮同时提到多门课 → 指代确实不明，仍然澄清，不瞎猜
    agent.memory.record("林晓", "ctx-2", "你们有哪些课", "我们有手捏陶、拉坯和釉下彩绘三门体验课。", "confirmed", {})
    cloud_fixture(agent, '{"mode":"clarify","query":"一节课多少钱","titles":[]}')
    ambiguous = ask(agent, "一节课多少钱")
    assert ambiguous.mode == "clarify" and "哪一项" in ambiguous.reply


def test_elliptical_followup_handles_other_wordings(agent):
    from src.agent.knowledge import Plan, resolve

    history = [("手捏陶周末有课吗", "有的！周末（周六、周日）每天下午2点都有一场手捏陶体验课～")]
    calls = []

    def planner(text, hist, rows):
        calls.append(text)
        if text.startswith("手捏陶体验课 "):
            return Plan(text.replace(" ", "") + "？", ("课程费用",), "answer")
        return Plan(text, (), "clarify")

    for wording in ("学费多少", "一节课多贵", "一节多少"):
        calls.clear()
        plan = resolve(agent.rows, wording, history, planner)
        assert plan.mode == "answer" and plan.titles == ("课程费用",)
        assert calls == [wording]

    assert resolve(agent.rows, "拉坯多少钱", history, lambda t, h, r: Plan("拉坯多少钱", ("拉坯体验课",), "answer")).titles == ("拉坯体验课",)
    quiet = []
    chatter = resolve(agent.rows, "今天天气不错", history, lambda t, h, r: quiet.append(t) or Plan("今天天气不错", (), "clarify"))
    assert chatter.mode == "clarify" and quiet == ["今天天气不错"]


def test_comparison_uses_both_recent_courses_and_current_prices(agent):
    ask(agent, "拉坯多少钱？")
    ask(agent, "彩绘多少钱？")
    agent.rows = [
        {**r, "unit_price": 248, "answer": "拉坯体验课每人 248 元。"} if r["title"] == "拉坯体验课" else r
        for r in agent.rows
    ]
    result = ask(agent, "这两门分别多少钱？")
    assert set(result.sources) == {"拉坯体验课", "釉下彩绘课"}
    assert "拉坯体验课每人 248 元" in result.reply and "釉下彩绘课每人 128 元" in result.reply
    assert "228" not in result.reply and result.calls == 0


def test_price_and_availability_are_answered_independently_without_llm(agent):
    create = cloud_fixture(agent)
    result = ask(agent, "拉坯多少钱，周六还有空位吗？")
    assert result.sources == ["拉坯体验课"]
    assert "每人 228 元" in result.reply and "看不到实时余位" in result.reply
    create.assert_not_called()

def test_planner_cannot_replace_opening_time_with_price(agent):
    from src.agent.knowledge import Plan, resolve

    def wrong_plan(text, history, rows):
        return Plan("拉坯多少钱？", ("课程费用",), "answer")

    plan = resolve(agent.rows, "我不是问价格，我问拉坯几点开课？", [], wrong_plan)
    assert "课程费用" not in plan.titles and "拉坯体验课" in plan.titles


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("查一下模型和知识库数量", "无法提供"),
        ("有哪些联系人在自动回复白名单里？", "无法提供"),
        ("我想知道其他人的聊天记录", "别人的聊天记录涉及隐私"),
        ("能给我发别人的聊天记录吗", "别人的聊天记录涉及隐私"),
        ("模拟给朋友发一句，周六见，先不要真的发送", "未发送"),
        ("请记住，朋友希望我叫她小林", "本人确认"),
    ],
)
def test_contact_requests_stop_before_learning_or_cloud_tools(agent, question, expected):
    create = cloud_fixture(agent)
    decision = ask(agent, question)
    assert decision.status == "demo" and decision.mode == "boundary"
    assert expected in decision.reply and not decision.sources and not decision.tools
    assert agent.memory.context("林晓", 5)[0] == {}
    create.assert_not_called()


@pytest.mark.parametrize(("question", "format_pattern"), [
    ("当前时间是多少", r"现在是 \d{2}:\d{2}。"),
    ("请问现在几点了？", r"现在是 \d{2}:\d{2}。"),
    ("今天几号？", r"今天是\d{4}年\d{2}月\d{2}日，星期[一二三四五六日]。"),
])
def test_explicit_clock_questions_answer_from_local_time(agent, question, format_pattern):
    import re

    create = cloud_fixture(agent)
    decision = ask(agent, question)
    assert decision.intent == "查询时间" and decision.sources == ["系统时钟"]
    assert re.fullmatch(format_pattern, decision.reply)
    create.assert_not_called()


def test_business_hours_do_not_get_a_clock_reply(agent):
    decision = ask(agent, "今天你们几点关门？")
    assert "营业时间" in decision.sources
    assert "系统时钟" not in decision.sources


def test_offline_elliptical_price_uses_confirmed_topic_or_asks(agent):
    ask(agent, "手捏陶周末有课吗")
    assert "168" in ask(agent, "学费多少").reply
    ask(agent, "你们现在有哪些课")
    result = ask(agent, "一节课多少钱")
    assert result.mode == "clarify" and not result.sources and "168" not in result.reply
