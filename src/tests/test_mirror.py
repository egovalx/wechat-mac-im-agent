"""Tests for read-only real-WeChat MirrorBridge (replies ONLY inside simulator, zero risk)."""

from dataclasses import replace

from fastapi.testclient import TestClient

from src.agent.memory import Memory
from src.agent.mirror import MirrorBridge
from src.agent.settings import Settings
from src.agent.simulator import simulator_app
from src.agent.whitelist import WhitelistStore
from src.models.base import ChatListItem, ChatMessage, PerceptionResult, Rect, SenderType

HOST = "http://127.0.0.1"
HEADERS = {"origin": HOST, "x-sim-control": "1"}


def make_frame(name: str, *lines: str, rows=(), group=False) -> PerceptionResult:
    messages = []
    for line in lines:
        own = line.startswith(">")
        messages.append(
            ChatMessage(
                line.removeprefix(">"),
                "自己" if own else name,
                SenderType.SELF if own else SenderType.OTHER,
                name,
            )
        )
    items = [ChatListItem(who, preview, count, "13:50", Rect(5, 10, 100, 50)) for who, count, preview in rows]
    return PerceptionResult(
        name,
        messages,
        items,
        "",
        is_group=group,
        scale_factor=2,
        window_rect=Rect(10, 10, 900, 680),
        debug_info={"real_mirror_test": True},
    )


def test_mirror_bridge_is_strictly_read_only_and_supports_multiturn_shadow_replies(tmp_path):
    cfg = replace(Settings.load(demo=True, isolated=True), allow_send=True)
    wl = WhitelistStore(tmp_path / "whitelist.json", seed={"林晓"})
    bridge = MirrorBridge(cfg, whitelist=wl, memory=Memory(":memory:"))
    try:
        # Strict zero-risk invariant: never sends or clicks real WeChat even if cfg.allow_send was True
        assert bridge.cfg.allow_send is False
        assert bridge.monitor.sender is None
        assert bridge.monitor.switch is None

        # Frame 1: baseline establishes real chat without replying to historical messages
        d1 = bridge.process_frame(
            make_frame("林晓", "你好", rows=[("林晓", "", "你好"), ("王五", "1", "请问营业时间")])
        )
        assert d1["status"] == "idle"
        snap = bridge.state_snapshot()
        assert snap["active"] == "林晓"
        assert [c["name"] for c in snap["candidates"]] == ["王五"]
        assert not any(m["simReply"] for m in snap["items"][0]["messages"])

        # Frame 2: real WeChat receives a new question -> simulated reply appears ONLY in mirror state
        d2 = bridge.process_frame(make_frame("林晓", "你好", "周六手捏陶多少钱？"))
        assert d2["status"] == "draft" and "168" in d2["reply"]
        msgs = bridge.state_snapshot()["items"][0]["messages"]
        assert msgs[-1]["simReply"] is True and "168" in msgs[-1]["text"]

        # Frame 3: real WeChat frame stays identical (we never sent to real WeChat!)
        # -> no duplicate reply AND simulated green reply bubble stays preserved!
        d3 = bridge.process_frame(make_frame("林晓", "你好", "周六手捏陶多少钱？"))
        assert d3["status"] == "idle"
        msgs_after = bridge.state_snapshot()["items"][0]["messages"]
        assert sum(1 for m in msgs_after if m["simReply"]) == 1

        # Frame 4: real WeChat follow-up uses confirmed shadow memory -> accurately computes 2 * 168 = 336!
        d4 = bridge.process_frame(make_frame("林晓", "你好", "周六手捏陶多少钱？", "那我们俩呢？"))
        assert d4["status"] == "draft" and "336" in d4["reply"]
        assert sum(1 for m in bridge.state_snapshot()["items"][0]["messages"] if m["simReply"]) == 2
    finally:
        bridge.stop()


def test_mirror_endpoints_hot_whitelist_and_hot_knowledge(tmp_path):
    cfg = Settings.load(demo=True, isolated=True)
    wl = WhitelistStore(tmp_path / "whitelist.json", seed={"林晓"})
    bridge = MirrorBridge(cfg, whitelist=wl, memory=Memory(":memory:"))
    try:
        with TestClient(simulator_app(mirror=bridge), base_url=HOST) as client:
            assert client.get("/mode").json() == {"model": "offline", "cloud": False, "mirror": True}

            # Real stranger 王五 messages while not whitelisted -> captured in candidates, no reply
            bridge.process_frame(make_frame("王五", "旧消息"))
            bridge.process_frame(make_frame("王五", "旧消息", "营业时间是什么？"))
            state = client.get("/mirror/state").json()
            assert any(c["name"] == "王五" for c in state["candidates"])
            assert not any(m["simReply"] for m in state["items"][0]["messages"])

            # 1-click hot-add 王五 via mirror console API (zero restart!)
            # -> immediately generates simulated reply for 王五's unanswered incoming message!
            added = client.post("/contacts/add", json={"name": "王五"}, headers=HEADERS)
            assert added.status_code == 200 and "王五" in added.json()["contacts"]
            state_after = client.get("/mirror/state").json()
            assert any(m["simReply"] and "19:00" in m["text"] for m in state_after["items"][0]["messages"])

            # Repeating the same real frame does NOT duplicate the simulated reply
            assert bridge.process_frame(make_frame("王五", "旧消息", "营业时间是什么？"))["status"] == "idle"
            assert sum(1 for m in client.get("/mirror/state").json()["items"][0]["messages"] if m["simReply"]) == 1

            # Next new real message triggers another simulated reply cleanly
            d = bridge.process_frame(make_frame("王五", "旧消息", "营业时间是什么？", "你们几点关门？"))
            assert d["status"] == "draft" and "19:00" in d["reply"]

            # Pause & clear endpoints
            assert client.post("/mirror/pause", json={"paused": True}, headers=HEADERS).json()["paused"] is True
            assert client.post("/mirror/clear", json={}, headers=HEADERS).json()["items"] == []
    finally:
        bridge.stop()


def test_adaptive_divider_detection_across_resized_window_widths(tmp_path):
    from PIL import Image

    from src.agent.desktop import detect_divider_x

    for width, height, divider in [(733, 640, 260), (1440, 900, 340), (2200, 1280, 620)]:
        img = Image.new("RGB", (width, height), (255, 255, 255))
        img.paste((242, 242, 242), (0, 0, divider, height))
        img.paste((225, 225, 225), (divider, 0, divider + 1, height))
        p = tmp_path / f"wechat_{width}x{height}.png"
        img.save(p)
        w, h, found = detect_divider_x(str(p))
        assert (w, h) == (width, height)
        assert found is not None and abs(found - divider) <= 2


def test_build_adaptive_reader_lowers_both_capture_and_pipeline_min_dimensions(monkeypatch):
    from src.agent.desktop import build_adaptive_reader

    monkeypatch.setenv("DASHSCOPE_API_KEY", "synthetic")
    cfg = Settings.load(demo=True, isolated=True)
    reader = build_adaptive_reader(cfg)
    assert reader.MIN_WINDOW_WIDTH == 500 and reader.MIN_WINDOW_HEIGHT == 460
    assert reader.capture.min_effective_width == 500 and reader.capture.min_effective_height == 460


