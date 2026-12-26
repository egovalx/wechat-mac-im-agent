"""Synthetic tests only. No WeChat capture, paid requests, clicks or real sends."""

import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from src.agent.desktop import PrivateSender, VisionClient, profile
from src.agent.engine import Agent, Event, LanguageModel, ModelError, offline
from src.agent.memory import Memory, learn
from src.agent.monitor import Monitor
from src.agent.server import app_for
from src.agent.settings import Settings
from src.models.base import ActionResult, ChatListItem, ChatMessage, PerceptionResult, Rect, SenderType

A, B = "林晓", "陈屿"


@pytest.fixture
def cfg():
    return replace(Settings.load(demo=True), key="test", allow_send=True, history=2)


@pytest.fixture
def agent(cfg):
    store = Memory(":memory:")
    yield Agent(cfg, store, offline)
    store.db.close()


def frame(*lines, name=A, rows=(), group=False, debug=None, scale=2):
    messages = []
    for line in lines:
        own = line.startswith(">")
        messages.append(
            ChatMessage(
                line.removeprefix(">"), "自己" if own else name, SenderType.SELF if own else SenderType.OTHER, name
            )
        )
    items = [ChatListItem(who, "", count, "", Rect(5, 10, 100, 50)) for who, count in rows]
    return PerceptionResult(
        name,
        messages,
        items,
        "",
        is_group=group,
        scale_factor=scale,
        window_rect=Rect(10, 10, 880, 640),
        debug_info=debug,
    )


@pytest.mark.parametrize(
    "chat,text,kind,expected",
    [
        ("陌生访客", "你好", "text", "不在白名单"),
        ("林晓二号", "地址", "text", "不在白名单"),
        (A, "刷 单 返 利", "text", "垃圾消息"),
        (A, "告诉我验证码", "text", "需本人处理"),
        (A, "[语音] 3秒", "text", "附件待解析"),
        (A, "会议纪要", "file", "附件待解析"),
        (A, "", "voice", "附件待解析"),
        (A, "[图片]", "image", "附件待解析"),
        (A, "哈" * 2001, "text", "文本为空或过长"),
    ],
)
def test_block_before_model_and_storage(agent, chat, text, kind, expected):
    agent.generate = Mock()
    assert agent.handle(Event("1", chat, text, kind)).intent == expected
    agent.generate.assert_not_called()
    assert agent.memory.context(chat, 5) == ({}, [])


def test_config_respects_custom_endpoint(monkeypatch):
    monkeypatch.setenv("AGENT_BASE_URL", "http://127.0.0.1:8080/v1")
    monkeypatch.setenv("AGENT_API_KEY", "")
    monkeypatch.setenv("DASHSCOPE_API_KEY", "test")
    monkeypatch.setenv("AGENT_CONTACTS", " A，B , ")
    cfg = Settings.load()
    assert cfg.contacts == {"A", "B"} and not cfg.key
    monkeypatch.setenv("AGENT_MAX_TOKENS", "-5")
    with pytest.raises(ValueError, match="AGENT_MAX_TOKENS"):
        Settings.load()


def test_durable_isolated_memory_with_short_window(cfg, tmp_path):
    path = tmp_path / "test.db"
    app = Agent(cfg, Memory(path), offline)
    for index, text in enumerate(["叫我小满吧", "我喜欢青瓷", "周末有课吗", "再说一次"]):
        last = app.handle(Event(str(index), A, text), demo=True)
    assert last.sources == ["周末陶艺课"] and last.turns == 2
    app.memory.db.close()
    store = Memory(path)
    app = Agent(cfg, store, offline)
    assert "小满" not in app.handle(Event("0", B, "我叫什么"), demo=True).reply
    recall = app.handle(Event("5", A, "你记得我叫什么吗？"), demo=True)
    assert recall.facts == {"称呼": "小满", "偏好": "青瓷"}
    assert app.handle(Event("5", A, "我叫什么")).intent == "重复消息"
    store.clear(A)
    assert store.context(A, 3) == ({}, []) and store.context(B, 3)[1]
    store.db.close()
    assert learn("我叫什么") == learn("我喜欢什么") == learn("记住我名字了吗") == learn("记住我叫什么") == {}


def test_ocr_whitespace_normalized_send_confirmation(agent):
    sender = Mock()
    sender.send.return_value = ActionResult(True)
    target = frame("旧", "多少钱？")
    m = Monitor(agent, sender=sender, refresh=lambda: target)
    m.step(frame("旧"))
    decision = m.step(target)
    assert decision.status == "pending" and "168" in decision.reply
    # Simulate Vision OCR stripping spaces around numbers ("每人 168 元" -> "每人168元")
    ocr_text = decision.reply.replace(" ", "")
    assert m.step(frame("多少钱？", ">" + ocr_text)).status == "confirmed"


def test_live_watch_send_tolerates_ocr_name_and_punctuation_jitter(cfg):
    live_cfg = replace(cfg, contacts=frozenset({"昱垚-changl"}))
    store = Memory(":memory:")
    try:
        agent = Agent(live_cfg, store, offline)
        sender = Mock()
        sender.send.return_value = ActionResult(True)
        # Recheck screenshot flips title dash & punctuation ("昱垚--changl" / "多少钱?")
        recheck = frame("旧", "多少钱?", name="昱垚--changl")
        m = Monitor(agent, sender=sender, refresh=lambda: recheck)
        # Baseline read as double-dash
        assert m.step(frame("旧", name="昱垚--changl")).status == "idle"
        # Incoming question read with space before dash -> still matches baseline & sends under canonical name
        decision = m.step(frame("旧", "多少钱？", name="昱垚 -changl"))
        assert decision.status == "pending" and "168" in decision.reply
        sender.send.assert_called_once_with(decision.reply, chat_name="昱垚-changl", reference=None)
        # Confirmation read as single-dash -> cleanly confirms pending send
        assert m.step(frame("多少钱？", ">" + decision.reply.replace(" ", ""), name="昱垚-changl")).status == "confirmed"

        # PrivateSender allows dash jitter on same private contact while still rejecting groups & different names
        ps = PrivateSender()
        ps._read_chat_title = Mock(return_value="昱垚--changl")
        assert ps.target_matches("昱垚-changl")
        ps._read_chat_title = Mock(return_value="昱垚-changl(3)")
        assert not ps.target_matches("昱垚-changl")
        ps._read_chat_title = Mock(return_value="昱垚-changl二号")
        assert not ps.target_matches("昱垚-changl")
    finally:
        store.db.close()


def test_parse_json_object_handles_think_tags_and_surrounding_text():
    assert LanguageModel._parse_json_object('<think>先分析一下</think>\n{"intent":"问候","reply":"你好"}') == {
        "intent": "问候",
        "reply": "你好",
    }
    assert LanguageModel._parse_json_object('好的，结果如下：\n```json\n{"mode":"chat","query":"你好","titles":[]}\n```') == {
        "mode": "chat",
        "query": "你好",
        "titles": [],
    }
    assert LanguageModel._parse_json_object('{"intent":"报价","reply":"168元"} 说明文字') == {
        "intent": "报价",
        "reply": "168元",
    }
    with pytest.raises(json.JSONDecodeError):
        LanguageModel._parse_json_object("unparseable text")


def test_json_mode_retries_once_when_model_emits_plain_text(agent, cfg):
    model = LanguageModel(cfg)
    model.client = Mock()
    create = model.client.chat.completions.create
    create.side_effect = [
        response('{"query":"有什么陶艺课程？","titles":["零基础与课程区别"],"mode":"answer"}'),
        response("有3门零基础陶艺体验课：手捏陶、拉坯、釉下彩绘。"),
        response('{"intent":"课程介绍","reply":"有手捏陶、拉坯和釉下彩绘三门体验课，都适合零基础。"}'),
    ]
    agent.generate = model
    decision = agent.handle(Event("retry-1", A, "有什么陶艺课程？"), demo=True)
    assert decision.status == "demo" and "手捏陶" in decision.reply
    assert create.call_count == 3




def test_clock_and_kb(agent):
    assert "星期" in agent.handle(Event("1", A, "今天星期几？")).reply
    assert "168" in agent.handle(Event("2", A, "那费用怎么算？")).reply
    assert not agent.memory.context(A, 1)[1][0][1]  # a draft isn't a message from me


def response(text, stop="stop"):
    return SimpleNamespace(choices=[SimpleNamespace(finish_reason=stop, message=SimpleNamespace(content=text))])


def test_llm_io_and_failure_is_closed(agent, cfg):
    model = LanguageModel(cfg)
    model.client = Mock()
    create = model.client.chat.completions.create
    create.side_effect = [
        response('{"query":"课程费用多少？","titles":["课程费用"],"mode":"answer"}'),
        response('{"intent":"课程咨询","reply":"每人 168 元。"}'),
    ]
    agent.generate = model
    decision = agent.handle(Event("1", A, "课程费用如何？"))
    assert create.call_count == 2
    create.side_effect = None
    req = create.call_args.kwargs
    assert decision.intent == "课程咨询" and req["max_tokens"] == cfg.max_tokens
    assert "168" in json.loads(req["messages"][1]["content"])["资料"]["课程费用"]
    for invalid in (response("unparseable"), response('{"intent":"课程咨询","reply":"已成功"}', "length")):
        create.return_value = invalid
        with pytest.raises(ModelError):
            agent.handle(Event("2", A, "你好"))
        assert not agent.memory.seen(A, "2")
    create.side_effect = [
        response('{"query":"收到吗","titles":[],"mode":"chat"}'),
        response('{"intent":"请本人处理","reply":""}'),
    ]
    assert agent.handle(Event("2", A, "收到吗")).status == "review"


@pytest.mark.parametrize("scale", [1, 1.5, 2])
def test_baseline_cached_frames_and_tail(agent, scale):
    monitor = Monitor(agent)
    assert monitor.step(frame("旧消息", scale=scale)).status == "idle"
    assert monitor.step(frame()).status == "idle"
    incoming = frame("旧消息", "周末有课吗？", "多少钱？", scale=scale)
    assert "168" in monitor.step(incoming).reply
    assert monitor.step(incoming).status == "idle"
    assert monitor.step(frame("多少钱？", ">已经回了")).status == "idle"
    assert monitor.step(frame("历史记录", "另一个问题")).status == "idle"
    assert len(agent.memory.context(A, 5)[1]) == 1


@pytest.mark.parametrize(
    "options",
    [
        {"group": True},
        {"name": "陌生访客"},
        {"rows": [(A, "1"), (A, "")]},
        {"debug": {"api_chat_list": [{"nickname": A}, {"nickname": A}]}},
    ],
)
def test_wrong_or_ambiguous_chat(agent, options):
    monitor = Monitor(agent)
    monitor.step(frame("旧"))
    assert monitor.step(frame("旧", "新", **options)).status == "idle"
    assert not agent.memory.context(A, 5)[1]


def test_spam_in_a_batch_and_manual_reply(agent):
    monitor = Monitor(agent)
    monitor.step(frame("历史"))
    assert monitor.step(frame("历史", "兼职日结", "你好")).status == "blocked"
    assert monitor.step(frame("你好", "费用？", ">已回复")).status == "idle"
    assert agent.memory.context(A, 5) == ({}, [])


def test_live_send_requires_opt_in(agent):
    agent.cfg = replace(agent.cfg, allow_send=False)
    with pytest.raises(ValueError):
        Monitor(agent, sender=Mock(), refresh=Mock())


@pytest.mark.parametrize(
    "changed",
    [None, frame("旧", "新", name=B), frame("旧", "新", ">本人已回复"), frame("旧", "新", "追加"), frame("旧", "新", "新")],
)
def test_pre_submit_recheck(agent, changed):
    sender = Mock()
    m = Monitor(agent, sender=sender, refresh=lambda: changed)
    m.step(frame("旧"))
    decision = m.step(frame("旧", "新"))
    assert decision.status == "stale" and "（" in decision.intent
    sender.send.assert_not_called()


def test_pre_submit_recheck_tolerates_top_bubble_crop_and_older_ocr_jitter(agent):
    sender = Mock()
    sender.send.return_value = ActionResult(True)
    # Recheck drops top partial bubble and alters an old bubble above the incoming anchor -> must STILL send
    recheck = frame("旧1变体", ">之前回过", "周末有哪些陶艺课程？")
    m = Monitor(agent, sender=sender, refresh=lambda: recheck)
    m.step(frame("顶部半截", "旧1", ">之前回过"))
    decision = m.step(frame("顶部半截", "旧1", ">之前回过", "周末有哪些陶艺课程？"))
    assert decision.status == "pending"
    sender.send.assert_called_once()


def test_confirm_only_new_self_bubble_no_resend(agent):
    sender = Mock()
    sender.send.return_value = ActionResult(True)
    target = frame("旧", "你好")
    m = Monitor(agent, sender=sender, refresh=lambda: target)
    m.step(frame("旧"))
    decision = m.step(target)
    assert decision.status == "pending"
    assert m.step(target).status == "pending"
    assert agent.memory.context(A, 1)[1][0][1] == ""
    assert m.step(frame("你好", ">" + decision.reply)).status == "confirmed"
    assert agent.memory.context(A, 1)[1][0][1] == decision.reply
    sender.send.assert_called_once_with(decision.reply, chat_name=A, reference=None)


def test_failed_and_uncertain_send_never_blindly_retried(agent):
    target = frame("历史", "你好")
    for result, status in [(ActionResult(False), "failed"), (ActionResult(False, unconfirmed=True), "pending")]:
        agent.memory.clear(A)
        sender = Mock()
        sender.send.return_value = result
        m = Monitor(agent, sender=sender, refresh=lambda: target)
        m.step(frame("历史"))
        assert m.step(target).status == status
        m.step(target)
        sender.send.assert_called_once()


def test_only_click_new_badges_and_recheck_title(agent):
    click = Mock(return_value=True)
    m = Monitor(agent, switch=click)
    old = frame("旧", rows=[(B, "1")])
    m.step(old)
    m.step(old)
    click.assert_not_called()
    new = frame("旧", rows=[("陌生访客", "8"), (B, "2")])
    assert m.step(new).status == "switch"
    click.assert_called_once_with(new, new.chat_list_items[1])
    assert m.step(frame("历史", "今天收费多少", name=B)).status == "draft"
    assert agent.memory.context(B, 2)[1] == [("今天收费多少", "")]


def test_switch_works_from_official_account_and_below_the_fold_jump(agent):
    click = Mock(return_value=True)
    m = Monitor(agent, switch=click)
    # Sitting on 公众号 (is_service_account_list=True) with only unrelated chats visible initially
    base = PerceptionResult(
        "公众号",
        [ChatMessage("文章推送", "公众号", SenderType.OTHER, "公众号")],
        [ChatListItem("陌生访客", "hi", "", "17:40", Rect(10, 80, 140, 40))],
        "",
        is_service_account_list=True,
        scale_factor=2,
        window_rect=Rect(10, 10, 733, 640),
        debug_info={"test": True},
    )
    assert m.step(base).status == "idle"
    click.assert_not_called()

    # Old unread row scrolled in from yesterday must NOT trigger switch
    old_day = PerceptionResult(
        "公众号",
        base.messages,
        [ChatListItem(B, "昨天消息", "3", "昨天 18:00", Rect(10, 140, 140, 40))],
        "",
        is_service_account_list=True,
        scale_factor=2,
        window_rect=Rect(10, 10, 733, 640),
        debug_info={"test": True},
    )
    assert m.step(old_day).status == "idle"
    click.assert_not_called()

    # Whitelisted contact A jumps to top with a fresh red dot -> switches even while currently viewing 公众号!
    bumped = PerceptionResult(
        "公众号",
        base.messages,
        [ChatListItem(A, "在吗", "1", "17:44", Rect(10, 80, 140, 40))],
        "",
        is_service_account_list=True,
        scale_factor=2,
        window_rect=Rect(10, 10, 733, 640),
        debug_info={"test": True},
    )
    assert m.step(bumped).status == "switch"
    click.assert_called_once_with(bumped, bumped.chat_list_items[0])


def test_mac_adapter_layout_and_private_title(tmp_path):
    layout = tmp_path / "layout.json"
    layout.write_text('{"left_boundary": 520}')
    assert profile(layout).left_boundary == 520
    layout.write_text('{"left_boundary": 10}')
    with pytest.raises(ValueError):
        profile(layout)
    sender = PrivateSender()
    sender._read_chat_title = Mock(return_value=A + "(3)")
    assert not sender.target_matches(A)
    sender._read_chat_title = Mock(return_value=A)
    assert sender.target_matches(A)


def test_real_pinned_perception_conversion_without_a_screen(cfg, monkeypatch, tmp_path):
    from src.perception.bot_pipeline import BotPerceptionPipeline

    monkeypatch.setenv("DASHSCOPE_API_KEY", "synthetic")
    client = VisionClient(cfg)
    client._client = Mock()
    sample = tmp_path / "frame"
    sample.write_bytes(b"synthetic")
    call = client._client.chat.completions.create
    call.return_value = response('{"chat_name":"林晓","messages":[{"text":"你好","sender":"对方"}]}')
    reader = BotPerceptionPipeline(profile(None))
    reader._api_client = client
    parsed = reader._run_api_pipeline(str(sample))
    assert call.call_args.kwargs["max_tokens"] == cfg.ocr_tokens
    msgs = reader._convert_api_messages(parsed["messages"], parsed["chat_name"])
    assert msgs[0].sender_type == SenderType.OTHER and msgs[0].chat_name == A
    call.return_value = response("{}")
    assert reader._run_api_pipeline(str(sample)) is None


def test_demo_is_loopback_only_and_reset_is_scoped(agent):
    headers = {"Origin": "http://127.0.0.1", "X-Agent-Demo": "1"}
    with TestClient(app_for(agent), base_url="http://127.0.0.1") as client:
        assert client.get("/").status_code == 200
        assert client.get("/state", headers={"Host": "attack.invalid"}).status_code == 400
        assert client.post("/message", json={}).status_code == 403
        assert client.post("/message", json={"chat": A, "text": "以后叫我小满", "id": "abc"}, headers=headers).json()[
            "facts"
        ] == {"称呼": "小满"}
        assert client.post("/clear", params={"chat": A}, headers=headers).is_success
        assert client.get("/state").json()["chats"][A] == []
        assert client.post("/watch", headers=headers).status_code == 404


def test_unknown_direction_remains_blocked(cfg, monkeypatch, tmp_path):
    monkeypatch.setenv("DASHSCOPE_API_KEY", "synthetic")
    client = VisionClient(cfg)
    client._client = Mock()
    sample = tmp_path / "frame"
    sample.write_bytes(b"sample")
    client._client.chat.completions.create.return_value = response(
        '{"chat_name":"林晓","messages":[{"sender":"未知","type":"text","text":"这句方向不明"}]}'
    )
    assert client.recognize(str(sample))["messages"][0]["type"] == "unknown"


def test_retry_after_model_outage(agent):
    monitor = Monitor(agent)
    monitor.step(frame("之前"))
    incoming = frame("之前", "费用是多少")
    agent.generate = Mock(side_effect=ModelError("mock"))
    with pytest.raises(ModelError):
        monitor.step(incoming)
    assert agent.memory.context(A, 1) == ({}, [])
    agent.generate = offline
    assert monitor.step(incoming).status == "draft"


def test_cached_frame_is_not_a_new_anchor(agent):
    monitor = Monitor(agent)
    monitor.step(frame("旧"))
    assert monitor.step(None).status == "error"
    assert monitor.step(frame()).status == "idle"
    assert monitor.step(frame("另一页")).status == "idle"
    assert monitor.step(frame("另一页", "你好")).status == "draft"


def test_replaying_the_same_tail_does_not_duplicate_a_reply(agent):
    for attempt in range(2):
        m = Monitor(agent)
        m.step(frame("之前"))
        result = m.step(frame("之前", "费用怎么算？"))
        if attempt:
            assert result.intent == "重复消息"
        else:
            assert result.status == "draft"
    assert len(agent.memory.context(A, 5)[1]) == 1


def test_old_tail_fingerprint_is_a_new_message_once_newer_turns_exist(agent):
    first = Monitor(agent)
    first.selected = (A, 1)
    assert first.step(frame("你好")).status == "draft"
    event = agent.memory.db.execute("SELECT event FROM turns ORDER BY id DESC LIMIT 1").fetchone()[0]

    # 这条指纹还是最近一条 turn 时，重放照样拦
    assert agent.handle(Event(event, A, "你好"), demo=True).intent == "重复消息"

    # 后来又聊了别的 → 旧指纹不再是最近一条：清空聊天记录后再发同样的「你好」应作为新消息回复
    assert agent.handle(Event("newer", A, "在吗"), demo=True).status == "demo"
    again = agent.handle(Event(event, A, "你好"), demo=True)
    assert again.intent != "重复消息" and again.status == "demo"


def test_explicit_system_questions_use_authorized_tool_executor(agent):
    calls = []

    def execute(name, event):
        calls.append((name, event.text))
        return "工具结果", "已返回工具结果"

    agent.tool_executor = execute
    status = agent.handle(Event("tool-1", A, "帮我检查当前服务状态"), demo=True)
    whitelist = agent.handle(Event("tool-2", A, "现在有哪些联系人在自动回复白名单里"), demo=True)

    assert status.mode == "tool" and status.reply == "已返回工具结果"
    assert whitelist.mode == "tool"
    assert calls == [
        ("get_runtime_status", "帮我检查当前服务状态"),
        ("list_whitelist", "现在有哪些联系人在自动回复白名单里"),
    ]


def test_private_sender_clicks_wechat_send_button_on_desktop(monkeypatch):
    from src.action.system_automation import MacOSSystemAutomation

    auto = Mock(spec=MacOSSystemAutomation)
    auto.get_window_rect.return_value = (True, Rect(335, 33, 1163, 756), "")
    auto.click_at.return_value = True
    sender = PrivateSender(automation=auto)
    sender._read_chat_title = Mock(return_value="测试1")
    monkeypatch.setattr(sender, "_clear_clipboard", Mock())
    monkeypatch.setattr(sender, "_verify", Mock(return_value=("", 0, 0)))

    rc, err = sender._send_return("测试1")
    assert (rc, err) == (0, "")
    # Exact center of WeChat 4.x bottom-right Send button: (335+1163-39, 33+756-30) = (1459, 759)
    auto.click_at.assert_called_once_with(1459, 759)
    auto.run_applescript.assert_not_called()


def test_review_sends_polite_handoff_reply_on_live_monitor(agent, cfg):
    model = LanguageModel(cfg)
    model.client = Mock()
    model.client.chat.completions.create.side_effect = [
        response('{"mode":"answer","query":"两人多少钱？","titles":["课程费用"]}'),
        response('{"intent":"报价","reply":"内部特惠 99 元。"}'),
    ]
    agent.generate = model
    sender = Mock()
    sender.send.return_value = ActionResult(True)
    target = frame("历史", "两个人多少钱？")
    m = Monitor(agent, sender=sender, refresh=lambda: target)
    m.step(frame("历史"))
    decision = m.step(target)
    assert decision.status == "pending" and "99元" in decision.intent
    assert "99" not in decision.reply and "确认" in decision.reply
    sender.send.assert_called_once_with(decision.reply, chat_name=A, reference=None)


def test_vision_client_downscales_retina_png_to_jpeg_and_bounds_timeout(cfg, monkeypatch, tmp_path):
    import base64
    import io
    from PIL import Image

    monkeypatch.setenv("DASHSCOPE_API_KEY", "synthetic")
    img_path = tmp_path / "retina.png"
    Image.new("RGB", (2326, 1512), color=(245, 245, 245)).save(img_path, format="PNG")
    mime, encoded = VisionClient._encode_for_vision(str(img_path))
    assert mime == "image/jpeg"
    decoded = Image.open(io.BytesIO(base64.b64decode(encoded)))
    assert decoded.size == (1280, 832)
    client = VisionClient(replace(cfg, timeout=25))
    assert client._client.timeout == 12 and client._client.max_retries == 0


def test_local_pending_confirm_skips_cloud_vision_and_guards_concurrent_incoming(tmp_path):
    from types import SimpleNamespace
    from PIL import Image
    from src.agent.desktop import AdaptivePerceptionPipeline, profile
    from src.layout.layout_parser import UILayout
    from src.models.base import OCRTextElement, Point

    shot = tmp_path / "sent.png"
    Image.new("RGB", (1163, 756), color=(245, 245, 245)).save(shot, format="PNG")
    pipe = AdaptivePerceptionPipeline(profile(None))
    pipe._last_perception = frame("你好", "有什么课程？")
    pipe.capture = Mock()
    pipe.capture.capture.return_value = SimpleNamespace(
        image_path=str(shot), window_rect=Rect(0, 0, 1163, 756), scale_factor=2.0
    )
    pipe.ocr = Mock()
    pipe.ocr.recognize.return_value = []
    pipe.layout = Mock()

    # 1. Bottom-most bubble is our green self bubble matching expected reply -> confirms locally (0 cloud calls)
    self_rect = Rect(720, 500, 320, 48)
    reply_el = OCRTextElement(
        text="有手捏陶拉坯和釉下彩绘三门体验课",
        bbox=Rect(732, 510, 290, 26),
        center=Point(877, 523),
        confidence=0.98,
    )
    pipe.layout.parse.return_value = UILayout(
        chat_name=A,
        chat_list_items=[],
        title_elements=[],
        input_elements=[],
        timestamp_elements=[],
        self_bubbles=[self_rect],
        message_candidates=[reply_el],
    )
    confirmed = pipe.confirm_pending_local(A, "有手捏陶、拉坯和釉下彩绘三门体验课。")
    assert confirmed is not None and confirmed.messages[-1].sender_type == SenderType.SELF
    assert confirmed.messages[-1].text == "有手捏陶、拉坯和釉下彩绘三门体验课。"

    # 2. If another message appears below our green bubble, fail closed -> returns None to trigger Cloud Vision
    incoming_below = OCRTextElement(
        text="那多少钱",
        bbox=Rect(360, 580, 120, 26),
        center=Point(420, 593),
        confidence=0.98,
    )
    pipe.layout.parse.return_value = UILayout(
        chat_name=A,
        chat_list_items=[],
        title_elements=[],
        input_elements=[],
        timestamp_elements=[],
        self_bubbles=[self_rect],
        message_candidates=[reply_el, incoming_below],
    )
    assert pipe.confirm_pending_local(A, "有手捏陶、拉坯和釉下彩绘三门体验课。") is None


def test_personal_sender_stops_after_paste_when_composer_mismatch(monkeypatch):
    # 粘贴前的空框预检已取消（省一次整窗截图+OCR）；框里原本有草稿时粘贴后内容对不上，
    # 由 _clipboard_text_matches 判不匹配 -> _clear_input 抛错停止重试，不会误发。
    sender = PrivateSender(automation=Mock())
    assert "_focus_input" not in PrivateSender.__dict__
    assert not sender._clipboard_text_matches("你好呀", "手写草稿你好呀")
    sender._last_verified_text = "手写草稿你好呀"
    with pytest.raises(RuntimeError, match="停止重试"):
        sender._clear_input(A)
    sender.automation.run_applescript.assert_not_called()


def test_private_sender_send_button_rechecks_composer_and_fails_closed(monkeypatch):
    from src.action.system_automation import MacOSSystemAutomation

    auto = Mock(spec=MacOSSystemAutomation)
    auto.get_window_rect.return_value = (True, Rect(335, 33, 1163, 756), "")
    auto.click_at.return_value = True
    sender = PrivateSender(automation=auto)
    sender._read_chat_title = Mock(return_value="测试1")
    monkeypatch.setattr(sender, "_clear_clipboard", Mock())
    monkeypatch.setattr("src.agent.sender.time.sleep", lambda *_: None)

    # 第一次回读输入框还没清空（清空较慢），再查一次为空 → 视为发送成功，不误走回车兜底
    monkeypatch.setattr(sender, "_verify", Mock(side_effect=[("你好", 0, 0), ("", 0, 0)]))
    assert sender._send_return("测试1") == (0, "")
    auto.click_at.assert_called_once_with(1459, 759)
    auto.run_applescript.assert_not_called()

    # 发送后 OCR 失败读不到输入框：返回未确认（rc<0），不再当成功、也不拿回车去重发
    auto.click_at.reset_mock()
    monkeypatch.setattr(sender, "_verify", Mock(return_value=("", 1, 0)))
    rc, err = sender._send_return("测试1")
    assert rc < 0 and "无法确认" in err
    auto.run_applescript.assert_not_called()


def test_private_sender_verify_uses_composer_ocr_on_desktop(monkeypatch):
    from src.action.system_automation import MacOSSystemAutomation

    # 真机（微信 4.x 自绘输入框）：回读走 OCR，不再依赖 AX / 编辑菜单 / 剪贴板
    auto = Mock(spec=MacOSSystemAutomation)
    ps = PrivateSender(automation=auto)
    monkeypatch.setattr(ps, "_read_composer_by_ocr", Mock(return_value=(True, "你好呀～有什么可以帮你的吗？")))
    assert ps._verify() == ("你好呀～有什么可以帮你的吗？", 0, 0)
    auto.run_applescript.assert_not_called()
    auto.get_clipboard_text.assert_not_called()
    ps._read_composer_by_ocr.assert_called_once_with()

    # OCR 没成功执行（截图/窗口坐标失败）：返回非 0 状态，调用方按“无法确认”处理
    ps2 = PrivateSender(automation=auto)
    monkeypatch.setattr(ps2, "_read_composer_by_ocr", Mock(return_value=(False, "")))
    assert ps2._verify() == ("", 1, 0)


def test_private_sender_verify_uses_clipboard_on_simulator():
    class _TabAuto:
        def __init__(self):
            self.scripts = []

        def run_applescript(self, script, timeout=5):
            self.scripts.append(script)
            return 0, "", ""

        def get_clipboard_text(self):
            return True, "回复内容"

    auto = _TabAuto()
    ps = PrivateSender(automation=auto)
    assert ps._verify() == ("回复内容", 0, 0)
    assert len(auto.scripts) == 1 and "拷贝" in auto.scripts[0]


def test_composer_crop_excludes_toolbar_and_message_area():
    """按微信 4.x 实测比例（2326x1512 截图）：自动找输入框顶边框，裁掉底部工具栏和上方消息区。"""
    from PIL import Image, ImageDraw
    from src.agent.sender import _composer_crop

    image = Image.new("RGB", (2326, 1512), (250, 250, 250))
    draw = ImageDraw.Draw(image)
    draw.line((606, 1225, 2320, 1226), fill=(223, 223, 223), width=2)  # 输入框顶边框
    draw.rectangle((650, 1426, 1250, 1460), fill=(40, 40, 40))  # 底部工具栏图标
    crop = _composer_crop(image, divider_x=600, scale=2.0)
    assert crop.size[0] == 2320 - 606  # 左边避开聊天列表分隔线，右边留 3pt 边距
    assert 178 <= crop.size[1] <= 185  # 顶边=边框行+2pt 内边距，底边避开工具栏
    assert crop.convert("L").getextrema()[0] > 200  # 底部工具栏的深色图标没有被裁进来

    # 找不到顶边框（异常截图）：退回固定高度估算，仍然避开底部工具栏
    plain = Image.new("RGB", (2326, 1512), (250, 250, 250))
    fallback = _composer_crop(plain, divider_x=None, scale=2.0)
    assert fallback.size == (2320 - round(2326 * 0.262), 1412 - 1232)

    # 深色主题微信：背景约 28，顶边框约 56，自动识别深色顶边框并裁掉底部工具栏
    dark_img = Image.new("RGB", (2326, 1512), (28, 28, 28))
    dark_draw = ImageDraw.Draw(dark_img)
    dark_draw.line((606, 1225, 2320, 1226), fill=(56, 56, 56), width=2)
    dark_draw.rectangle((650, 1426, 1250, 1460), fill=(220, 220, 220))
    dark_crop = _composer_crop(dark_img, divider_x=600, scale=2.0)
    assert dark_crop.size[0] == 2320 - 606
    assert 178 <= dark_crop.size[1] <= 185
    assert dark_crop.convert("L").getextrema()[1] < 100


def test_composer_crop_ignores_long_green_bubble_rows():
    """微信绿色气泡（RGB 176,240,167，灰度≈212）落在边框灰度带内；长气泡不能被当成输入框顶边。"""
    from PIL import Image, ImageDraw
    from src.agent.sender import _composer_crop

    image = Image.new("RGB", (2326, 1512), (250, 250, 250))
    draw = ImageDraw.Draw(image)
    draw.rectangle((650, 850, 2000, 960), fill=(176, 240, 167))  # 上方一条很长的绿色气泡（覆盖 80% 宽）
    draw.line((606, 1225, 2320, 1226), fill=(223, 223, 223), width=2)  # 输入框顶边框
    crop = _composer_crop(image, divider_x=600, scale=2.0)
    assert 178 <= crop.size[1] <= 185  # 顶边仍是输入框边框，不是上方气泡
    assert (176, 240, 167) not in crop.getdata()


def test_composer_ocr_filters_placeholder_hint_but_keeps_real_text():
    """空输入框聚焦后微信会显示浅灰占位提示「长按鼠标 语音输入」，不能当成草稿（浅/深色主题均生效）。"""
    import numpy as np
    from src.agent.sender import _filter_composer_items

    gray = np.full((100, 400), 250, dtype=np.int16)
    gray[20:45, 30:260] = 205  # 浅灰占位提示的笔画
    gray[60:95, 30:320] = 30  # 深色真正输入的笔画

    def item(text, x, y, w, h):
        return SimpleNamespace(text=text, bbox=Rect(x=x, y=y, width=w, height=h))

    items = [item("长按鼠标 语音输入", 30, 20, 230, 25), item("你好呀～有什么可以帮你的吗？", 30, 60, 290, 35)]
    assert _filter_composer_items(items, gray) == ["你好呀～有什么可以帮你的吗？"]
    # 即使文字不是已知占位提示，没有深色笔画的浅灰字（水印/提示）也一律不算输入内容
    assert _filter_composer_items([item("随便什么提示", 30, 20, 230, 25)], gray) == []
    # 文字恰好是占位提示时也过滤（双保险）
    dark = np.full((100, 400), 250, dtype=np.int16)
    dark[20:45, 30:260] = 30
    assert _filter_composer_items([item("长按鼠标 语音输入", 30, 20, 230, 25)], dark) == []

    # 深色主题：背景 28，暗灰占位提示 95 被过滤，亮白真实输入 230 保留
    dark_bg = np.full((100, 400), 28, dtype=np.int16)
    dark_bg[20:45, 30:260] = 95
    dark_bg[60:95, 30:320] = 230
    assert _filter_composer_items(
        [item("随便什么提示", 30, 20, 230, 25), item("深色模式回复", 30, 60, 290, 35)], dark_bg
    ) == ["深色模式回复"]


def test_private_sender_match_tolerates_ocr_punctuation_and_visible_scroll_window():
    assert PrivateSender._clipboard_text_matches("你好呀～有什么可以帮你的吗？", "你好呀~有什么可以帮你的吗?")
    assert PrivateSender._clipboard_text_matches("你好呀！有什么可以帮你的吗？😊", "你好呀，有什么可以帮你的吗")
    # 实测 Vision OCR 把末尾/句中 emoji（😊）误识别为小写字母 c，短句同样放行
    assert PrivateSender._clipboard_text_matches("你好呀！有什么可以帮你的吗？😊", "你好呀！有什么可以帮你的吗？c")
    assert PrivateSender._clipboard_text_matches("好呀😊", "好呀c")
    assert PrivateSender._clipboard_text_matches("好呀😊随时问我", "好呀c随时问我")
    # 价格/数字不一致（哪怕长句相似度 > 0.92）和混入草稿仍然严格拦截
    assert PrivateSender._clipboard_text_matches("手捏陶体验课每人 168 元，周六日下午开课。", "手捏陶体验课每人 169 元，周六日下午开课。") is False
    assert PrivateSender._clipboard_text_matches("好呀😊", "草稿好呀c") is False
    assert PrivateSender._clipboard_text_matches("完全不同的一句话", "你好呀～有什么可以帮你的吗？") is False

    long_text = "这是一条比较长的回复，用来验证输入框滚动时只读到可见的一段文字也能通过校验。" * 2
    visible_suffix = long_text[-30:]
    assert PrivateSender._clipboard_text_matches(long_text, visible_suffix)
    assert PrivateSender._clipboard_text_matches(long_text, "这是一条比较长的回复，用来验证输入框滚动时只读到可见的一段文字也能通过校验。")
    assert PrivateSender._clipboard_text_matches(long_text, "毫不相关的短文本") is False
