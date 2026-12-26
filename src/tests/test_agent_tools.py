"""Tests for model-invoked tools (OpenAI-compatible function calling loop)."""

import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.agent.engine import Agent, Event, LanguageModel, offline
from src.agent.memory import Memory
from src.agent.settings import Settings
from src.agent.tools import ToolSpec, build_tools

A = "林晓"


@pytest.fixture
def cfg():
    return replace(Settings.load(demo=True), key="test", allow_send=True, history=2)


@pytest.fixture
def agent(cfg):
    a = Agent(cfg, Memory(":memory:"), offline)
    a.memory.record(A, "seed-1", "我叫小满，喜欢青瓷", "好的小满～", "confirmed", {"称呼": "小满", "偏好": "青瓷"})
    return a


def response(text, stop="stop", tools=None, tokens=10):
    message = SimpleNamespace(content=text, tool_calls=tools)
    return SimpleNamespace(
        choices=[SimpleNamespace(finish_reason=stop, message=message)],
        usage=SimpleNamespace(total_tokens=tokens),
    )


def tool_call(name, arguments=None, call_id="call_1"):
    return SimpleNamespace(
        id=call_id,
        type="function",
        function=SimpleNamespace(name=name, arguments=json.dumps(arguments or {}, ensure_ascii=False)),
    )


def test_search_knowledge_handler_returns_matching_rows(agent):
    tools = build_tools(agent, chat=A)
    assert "error" in tools["search_knowledge"].handler({"query": "  "})
    result = tools["search_knowledge"].handler({"query": "手捏陶体验课多少钱"})
    assert result["total_rows"] == len(agent.rows)
    assert any(m["title"] == "课程费用" and "168" in m["answer"] for m in result["matches"])


def test_semantic_fallback_uses_active_sqlite_vectors_only_after_keyword_miss(agent, cfg, tmp_path):
    from src.agent.embeddings import KnowledgeEmbeddings

    client = Mock()
    client.embeddings.create.return_value = SimpleNamespace(data=[SimpleNamespace(index=0, embedding=[3, 4])])
    filename = tmp_path / "vectors.sqlite3"
    row = {"title": "宠物入店", "keywords": ["宠物"], "answer": "店内欢迎牵绳的狗狗。"}
    agent.rows = [row]
    vectors = KnowledgeEmbeddings(filename, "text-embedding-v4", client, 0.70)
    assert vectors.index(agent.rows) == 1
    assert vectors.index(agent.rows) == 0
    vectorize = client.embeddings.create
    assert vectorize.call_count == 1
    assert vectorize.call_args.kwargs["input"] == ["宠物入店\n\n宠物\n店内欢迎牵绳的狗狗。"]

    model = LanguageModel(cfg)
    model.knowledge_embeddings = KnowledgeEmbeddings(filename, "text-embedding-v4", client, 0.70)
    agent.generate = model
    model.begin_turn()
    search = build_tools(agent, chat=A)["search_knowledge"].handler
    assert search({"query": "宠物能进门吗？"})["matches"][0]["title"] == row["title"]
    assert not search({"query": "你好"})["matches"]
    assert not search({"query": "这周六还有位吗？"})["matches"]
    assert vectorize.call_count == 1

    model.client = Mock()
    model.client.chat.completions.create.side_effect = [
        response('{"query":"能带毛孩子来吗？","mode":"chat","titles":[]}'),
        response("", stop="tool_calls", tools=[tool_call("search_knowledge", {"query": "能带毛孩子来吗？"})]),
        response('{"intent":"入店咨询","reply":"店内欢迎牵绳的狗狗。"}'),
    ]
    decision = agent.handle(Event("semantic", A, "能带毛孩子来吗？"), demo=True)
    assert decision.tools == ["search_knowledge"] and decision.reply == row["answer"]
    assert decision.semantic_hits == [row["title"]]
    assert vectorize.call_count == 2
    assert not search({"query": "能带毛孩子来吗？"})["matches"]
    assert vectorize.call_count == 2

    model.begin_turn()
    agent.rows = [{**row, "answer": "暂停携带动物入店。"}]
    assert not search({"query": "能带毛孩子来吗？"})["matches"]
    assert vectorize.call_count == 2
    assert model.knowledge_embeddings.index(agent.rows) == 1
    vectorize.side_effect = TimeoutError
    model.begin_turn()
    assert not search({"query": "能带毛孩子来吗？"})["matches"]


def test_embedding_defaults_and_background_index(monkeypatch, tmp_path):
    from threading import Event as ThreadEvent

    from src.agent.embeddings import KnowledgeEmbeddings
    from src.agent.simulator import simulator_app

    monkeypatch.setattr("src.agent.settings.load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.delenv("AGENT_EMBEDDING_ENABLED", raising=False)
    monkeypatch.delenv("AGENT_EMBEDDING_MODEL", raising=False)
    monkeypatch.setenv("DASHSCOPE_API_KEY", "test")
    cfg = replace(Settings.load(demo=True), key="test")
    assert cfg.embedding_model == "text-embedding-v4" and cfg.embedding_key
    assert not Settings.load(demo=True, isolated=True).embedding_model
    monkeypatch.setenv("AGENT_EMBEDDING_ENABLED", "0")
    assert not Settings.load(demo=True).embedding_model

    model = LanguageModel(cfg)
    vectors = KnowledgeEmbeddings(tmp_path / "vectors.sqlite3", cfg.embedding_model, Mock(), 0.70)
    indexed = ThreadEvent()
    indexed_titles = []

    def index(rows):
        indexed_titles.extend(row["title"] for row in rows)
        indexed.set()

    monkeypatch.setattr(vectors, "index", index)
    monkeypatch.setattr(model, "knowledge_embeddings", vectors)
    monkeypatch.setattr("src.agent.simulator.LanguageModel", lambda _: model)
    simulator_app()
    assert not indexed.is_set()
    simulator_app(llm=True)
    assert indexed.wait(timeout=2)
    assert "宠物与饮食规定" in indexed_titles


def test_contact_memory_tool_is_scoped_to_current_chat(agent):
    tools = build_tools(agent, chat=A)
    assert "error" in tools["get_contact_memory"].handler({"chat": "别人"})
    ok = tools["get_contact_memory"].handler({})
    assert ok["facts"]["称呼"] == "小满"
    assert ok["turns"] and ok["turns"][0]["question"] == "我叫小满，喜欢青瓷"


def test_llm_tool_loop_returns_device_clock(agent, cfg, monkeypatch):
    reading = {"日期": "2026年12月26日", "星期": "星期六", "时间": "18:42", "UTC偏移": "+0800"}
    monkeypatch.setattr("src.agent.tools.local_clock", lambda: reading)
    model = LanguageModel(cfg)
    model.client = Mock()
    create = model.client.chat.completions.create
    create.side_effect = [
        response("", stop="tool_calls", tools=[tool_call("get_current_time")]),
        response('{"intent":"查询时间","reply":"现在是 18:42。"}'),
    ]

    agent.generate = model
    decision = agent.handle(Event("clock", A, "帮我看看这台设备的时间"), demo=True)

    assert (decision.intent, decision.reply) == ("查询时间", "现在是 18:42。")
    assert decision.tools == ["get_current_time"]
    args = create.call_args_list
    assert "get_current_time" in {tool["function"]["name"] for tool in args[0].kwargs["tools"]}
    assert json.loads(args[1].kwargs["messages"][-1]["content"]) == reading


def test_llm_tool_loop_runs_search_knowledge_and_feeds_result_back(agent, cfg):
    model = LanguageModel(cfg)
    model.client = Mock()
    create = model.client.chat.completions.create
    create.side_effect = [
        response("", stop="tool_calls", tools=[tool_call("search_knowledge", {"query": "手捏陶体验课多少钱"})]),
        response('{"intent":"报价","reply":"手捏陶体验课每人 168 元。"}'),
    ]
    model.begin_turn()
    intent, reply = model({"来信": "手捏陶多少钱"}, tools=build_tools(agent, chat=A))
    assert intent == "报价" and "168" in reply
    assert model.usage.tools == ["search_knowledge"]
    assert model.usage.calls == 2 and model.usage.tokens == 20
    first, second = create.call_args_list
    # 工具轮：带 tools、去掉 response_format（部分供应商不允许与 tools 同用）
    assert "tools" in first.kwargs and "response_format" not in first.kwargs
    assert "tools" in second.kwargs and "response_format" not in second.kwargs
    # 第二轮请求带上了 assistant(tool_calls) 与 tool 结果，结果含 168
    roles = [m["role"] for m in second.kwargs["messages"]]
    assert roles == ["system", "user", "assistant", "tool"]
    tool_msgs = [m for m in second.kwargs["messages"] if m["role"] == "tool"]
    assert tool_msgs[0]["tool_call_id"] == "call_1"
    assert "168" in tool_msgs[0]["content"]


def test_tool_loop_caps_rounds_and_forces_final_answer(agent, cfg):
    model = LanguageModel(cfg)
    model.client = Mock()
    create = model.client.chat.completions.create
    create.side_effect = [
        response("", stop="tool_calls", tools=[tool_call("search_knowledge", {"query": "课程"})]),
        response("", stop="tool_calls", tools=[tool_call("search_knowledge", {"query": "课程"})]),
        response('{"intent":"闲聊","reply":"在的～"}'),
    ]
    model.begin_turn()
    assert model({"来信": "在吗"}, tools=build_tools(agent, chat=A)) == ("闲聊", "在的～")
    assert len(model.usage.tools) == 2
    assert create.call_count == 3
    assert "tools" not in create.call_args_list[-1].kwargs
    assert "response_format" in create.call_args_list[-1].kwargs


def test_tool_exception_is_reported_to_model_and_not_raised(agent, cfg):
    model = LanguageModel(cfg)
    model.client = Mock()
    create = model.client.chat.completions.create
    create.side_effect = [
        response("", stop="tool_calls", tools=[tool_call("boom")]),
        response('{"intent":"问候","reply":"你好呀"}'),
    ]
    tools = {"boom": ToolSpec("boom", "always fails", {"type": "object", "properties": {}}, lambda args: 1 / 0)}
    model.begin_turn()
    assert model({"来信": "hi"}, tools=tools) == ("问候", "你好呀")
    tool_msg = [m for m in create.call_args_list[1].kwargs["messages"] if m["role"] == "tool"][0]
    assert "ZeroDivisionError" in tool_msg["content"]


def test_unknown_tool_and_bad_arguments_are_reported_to_model(agent, cfg):
    model = LanguageModel(cfg)
    model.client = Mock()
    create = model.client.chat.completions.create
    bad_args = SimpleNamespace(id="call_2", function=SimpleNamespace(name="search_knowledge", arguments="{not json"))
    create.side_effect = [
        response("", stop="tool_calls", tools=[tool_call("no_such_tool", call_id="call_1"), bad_args]),
        response('{"intent":"闲聊","reply":"好的"}'),
    ]
    model.begin_turn()
    assert model({"来信": "hi"}, tools=build_tools(agent, chat=A)) == ("闲聊", "好的")
    tool_msgs = [m for m in create.call_args_list[1].kwargs["messages"] if m["role"] == "tool"]
    assert len(tool_msgs) == 2
    assert "未知工具" in tool_msgs[0]["content"]
    assert "error" in tool_msgs[1]["content"]
    assert model.usage.tools == ["no_such_tool", "search_knowledge"]


def test_provider_without_tool_support_falls_back_to_plain_generation(agent, cfg):
    model = LanguageModel(cfg)
    model.client = Mock()
    create = model.client.chat.completions.create
    create.side_effect = [
        RuntimeError("tools is not supported by this model"),
        response('{"intent":"问候","reply":"你好呀"}'),
    ]
    model.begin_turn()
    assert model({"来信": "hi"}, tools=build_tools(agent, chat=A)) == ("问候", "你好呀")
    assert "tools" in create.call_args_list[0].kwargs
    assert "tools" not in create.call_args_list[1].kwargs
    assert "response_format" in create.call_args_list[1].kwargs
    assert model.usage.tools == []


def _tool_model(cfg, *responses):
    model = LanguageModel(cfg)
    model.client = Mock()
    model.client.chat.completions.create.side_effect = list(responses)
    return model


def test_handle_uses_contact_memory_tool_to_answer(agent, cfg):
    # 「你还记得我叫什么吗」走本地 PURE_CHAT 短路（不调用 planner），模型生成时可调用工具
    model = _tool_model(
        cfg,
        response("", stop="tool_calls", tools=[tool_call("get_contact_memory", {"limit": 3})]),
        response('{"intent":"称呼确认","reply":"当然记得呀，你叫小满～"}'),
    )
    agent.generate = model
    decision = agent.handle(Event("e1", A, "你还记得我叫什么吗？"), demo=True)
    assert decision.status == "demo", (decision.status, decision.intent)
    assert "小满" in decision.reply
    assert decision.tools == ["get_contact_memory"]
    assert model.client.chat.completions.create.call_count == 2
    tool_msgs = [
        m
        for m in model.client.chat.completions.create.call_args_list[1].kwargs["messages"]
        if m["role"] == "tool"
    ]
    assert "小满" in tool_msgs[0]["content"]


def test_handle_accepts_price_backed_by_search_knowledge_tool(agent, cfg):
    model = _tool_model(
        cfg,
        response('{"query":"带爸妈去玩陶艺合适吗？","titles":[],"mode":"consult"}'),
        response("", stop="tool_calls", tools=[tool_call("search_knowledge", {"query": "手捏陶体验课多少钱"})]),
        response('{"intent":"体验推荐","reply":"很适合呀，手捏陶体验课每人 168 元，可以一起做。"}'),
    )
    agent.generate = model
    decision = agent.handle(Event("e2", A, "带爸妈去玩陶艺合适吗？"), demo=True)
    assert decision.status == "demo", (decision.status, decision.intent, decision.sources)
    assert "168" in decision.reply
    assert decision.tools == ["search_knowledge"]


def test_handle_still_blocks_price_not_backed_by_tool_result(agent, cfg):
    model = _tool_model(
        cfg,
        response('{"query":"带爸妈去玩陶艺合适吗？","titles":[],"mode":"consult"}'),
        response("", stop="tool_calls", tools=[tool_call("search_knowledge", {"query": "手捏陶体验课多少钱"})]),
        response('{"intent":"体验推荐","reply":"很适合呀，每人 999 元。"}'),
    )
    agent.generate = model
    decision = agent.handle(Event("e3", A, "带爸妈去玩陶艺合适吗？"), demo=True)
    assert decision.status == "review"
    assert "事实需复核" in decision.intent
    assert decision.reply == cfg.handoff_reply


def test_tool_query_numbers_are_not_evidence(agent, cfg):
    model = _tool_model(
        cfg,
        response('{"query":"适合约会吗？","titles":[],"mode":"consult"}'),
        response("", stop="tool_calls", tools=[tool_call("search_knowledge", {"query": "99 元"})]),
        response('{"intent":"报价","reply":"双人只要 99 元。"}'),
    )
    agent.generate = model
    decision = agent.handle(Event("echo", A, "适合约会吗？"), demo=True)
    assert decision.status == "review" and "99" not in decision.reply
