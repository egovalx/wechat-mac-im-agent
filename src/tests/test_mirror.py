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


def test_mirror_inject_simulated_message_replies_in_simulator_only(tmp_path):
    cfg = replace(Settings.load(demo=True, isolated=True), allow_send=True)
    wl = WhitelistStore(tmp_path / "whitelist.json", seed={"林晓"})
    bridge = MirrorBridge(cfg, whitelist=wl, memory=Memory(":memory:"))
    try:
        with TestClient(simulator_app(mirror=bridge), base_url=HOST) as client:
            # No active mirrored chat yet -> clear error, no crash
            empty = client.post("/mirror/inject", json={"text": "你好"}, headers=HEADERS).json()
            assert empty["ok"] is False

            # Establish the current mirrored chat from real WeChat baseline
            assert bridge.process_frame(make_frame("林晓", "你好"))["status"] == "idle"
            before = len(bridge.state_snapshot()["items"][0]["messages"])

            # Inject a simulated incoming message -> simulated reply only, never real send
            res = client.post("/mirror/inject", json={"text": "手捏陶体验课多少钱？"}, headers=HEADERS)
            assert res.status_code == 200
            data = res.json()
            assert data["ok"] is True and data["chat"] == "林晓" and "168" in data["reply"]
            msgs = bridge.state_snapshot()["items"][0]["messages"]
            assert len(msgs) == before + 2
            assert msgs[-2]["self"] is False and msgs[-2]["text"] == "手捏陶体验课多少钱？"
            assert msgs[-1]["simReply"] is True and "168" in msgs[-1]["text"]
            assert bridge.monitor.sender is None

            # Same injected text twice is treated as two distinct events
            again = client.post("/mirror/inject", json={"text": "手捏陶体验课多少钱？"}, headers=HEADERS).json()
            assert again["ok"] is True
            assert sum(1 for m in bridge.state_snapshot()["items"][0]["messages"] if m["simReply"]) == 2

            # Real WeChat frame stays unchanged -> no duplicate reply and injected turns preserved
            assert bridge.process_frame(make_frame("林晓", "你好"))["status"] == "idle"
            assert sum(1 for m in bridge.state_snapshot()["items"][0]["messages"] if m["simReply"]) == 2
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


def test_build_adaptive_reader_lowers_both_capture_and_pipeline_min_dimensions(monkeypatch, tmp_path):
    from PIL import Image

    from src.agent.desktop import build_adaptive_reader

    monkeypatch.setenv("DASHSCOPE_API_KEY", "synthetic")
    cfg = Settings.load(demo=True, isolated=True)
    reader = build_adaptive_reader(cfg)
    assert reader.MIN_WINDOW_WIDTH == 500 and reader.MIN_WINDOW_HEIGHT == 460
    assert reader.capture.min_effective_width == 500 and reader.capture.min_effective_height == 460

    # Light-mode #FFFFFF bubble on #F5F5F5 canvas (diff=10) must exceed pixel_diff_threshold even for tiny bubble
    base = Image.new("RGB", (733, 640), (245, 245, 245))
    with_bubble = base.copy()
    with_bubble.paste((255, 255, 255), (290, 420, 340, 456))
    with_caret = base.copy()
    with_caret.paste((20, 20, 20), (300, 560, 302, 580))  # inside composer (y > 0.78)
    p0, p1, p2 = tmp_path / "base.png", tmp_path / "bubble.png", tmp_path / "caret.png"
    base.save(p0)
    with_bubble.save(p1)
    with_caret.save(p2)
    assert reader._check_pixel_diff(str(p0), str(p1), reader.message_region) > reader.pixel_diff_threshold
    assert reader._check_pixel_diff(str(p0), str(p2), reader.message_region) == 0.0


def test_adaptive_layout_parser_parses_1x_733x640_sidebar_and_red_dot(tmp_path):
    from PIL import Image
    from wechat_reader.models.base import OCRTextElement, Point

    from src.agent.desktop import AdaptiveLayoutParser, profile

    def el(text: str, x: int, y: int, w: int, h: int) -> OCRTextElement:
        return OCRTextElement(text, Rect(x, y, w, h), Point(x + w // 2, y + h // 2), 0.99)

    # Simulate user's exact 1.0x non-Retina 733x640 Mac WeChat window (divider at x=260)
    img = Image.new("RGB", (733, 640), (255, 255, 255))
    img.paste((242, 242, 242), (0, 0, 260, 640))
    img.paste((225, 225, 225), (260, 0, 261, 640))
    # Draw a 10x10 red unread dot at top-right of Row 1 avatar (x=94..104, y=60..70)
    img.paste((250, 60, 50), (94, 60, 104, 70))
    shot = tmp_path / "wechat_1x.png"
    img.save(shot)

    # Short name "测试1" at x=114, y=64 (1x area = 32x14 = 448 < old hardcoded 1000, x=114 < old hardcoded 150!)
    elements = [
        el("公众号", 280, 18, 46, 18),
        el("测试1", 114, 64, 32, 14),
        el("你好呀", 114, 84, 38, 12),
        el("17:52", 212, 64, 34, 12),
        el("林晓", 114, 128, 28, 14),
        el("好的", 114, 148, 26, 12),
    ]
    parser = AdaptiveLayoutParser(profile(None))
    layout = parser.parse(elements, str(shot))
    assert layout.chat_name == "公众号"
    assert [r.nickname for r in layout.chat_list_items] == ["测试1", "林晓"]
    assert layout.chat_list_items[0].unread_count == "1"
    assert layout.chat_list_items[0].timestamp == "17:52"
    assert layout.chat_list_items[1].unread_count == ""


def test_mirror_preserves_simulated_replies_across_ocr_name_bubble_jitter_and_rekey(tmp_path):
    cfg = Settings.load(demo=True, isolated=True)
    wl_path = tmp_path / "whitelist.json"
    wl = WhitelistStore(wl_path, seed={"昱垚--changl"})
    bridge = MirrorBridge(cfg, whitelist=wl, memory=Memory(":memory:"))
    try:
        # Frame 1: OCR reads "昱垚--changl" with 3 historical bubbles
        assert bridge.process_frame(make_frame("昱垚--changl", "在吗？", "好的", "你好"))["status"] == "idle"

        # Frame 2: OCR flips title to "昱垚 -changl" and a new real question arrives -> simReply #1
        d1 = bridge.process_frame(make_frame("昱垚 -changl", "在吗？", "好的", "你好", "周六手捏陶多少钱？"))
        assert d1["status"] == "draft" and "168" in d1["reply"]

        # External process updates whitelist spelling to single dash "昱垚-changl"
        ext = WhitelistStore(wl_path)
        ext.remove("昱垚--changl")
        ext.add("昱垚-changl")

        # Transient empty OCR glitch frame must NOT wipe _real_tail or prior simReplies
        assert bridge.process_frame(make_frame("昱垚-changl"))["status"] == "idle"

        # Frame 3: OCR now reads "昱垚-changl", flips fullwidth punctuation ("在吗？" -> "在吗?"),
        # drops 1 char on older bubble ("好的" -> "好"), prepends a partial top bubble, AND appends a follow-up!
        d2 = bridge.process_frame(
            make_frame(
                "昱垚-changl",
                "顶部半截消息",
                "在吗?",
                "好",
                "你好",
                "周六手捏陶多少钱？",
                "那我们俩呢？",
            )
        )
        assert d2["status"] == "draft" and "336" in d2["reply"]

        # Frame 4: user sends a manual real message on real WeChat -> both previous simReplies MUST remain!
        d3 = bridge.process_frame(
            make_frame(
                "昱垚-changl",
                "在吗?",
                "好",
                "你好",
                "周六手捏陶多少钱？",
                "那我们俩呢？",
                ">收到，我看看",
            )
        )
        assert d3["status"] == "idle"

        snap = bridge.state_snapshot()
        assert len(snap["items"]) == 1
        assert snap["items"][0]["name"] == "昱垚-changl"
        msgs = snap["items"][0]["messages"]
        sim_replies = [m["text"] for m in msgs if m.get("simReply")]
        assert len(sim_replies) == 2
        assert "168" in sim_replies[0] and "336" in sim_replies[1]
        assert msgs[-1]["self"] is True and msgs[-1]["simReply"] is False and "收到" in msgs[-1]["text"]
    finally:
        bridge.stop()


def test_mirror_in_ui_live_send_toggle_permission_send_confirm_and_disarm(tmp_path):
    from unittest.mock import Mock

    from src.models.base import ActionResult

    cfg = Settings.load(demo=True, isolated=True)
    wl = WhitelistStore(tmp_path / "whitelist.json", seed={"林晓"})
    has_acc = [False]
    sender = Mock()
    sender.send.return_value = ActionResult(True)
    recheck_frame = [None]
    switch_cb = Mock(return_value=True)

    bridge = MirrorBridge(
        cfg,
        whitelist=wl,
        memory=Memory(":memory:"),
        sender_factory=lambda: sender,
        refresh_factory=lambda: (lambda: recheck_frame[0]),
        switch_factory=lambda: switch_cb,
        accessibility_check=lambda: has_acc[0],
    )
    try:
        with TestClient(simulator_app(mirror=bridge), base_url=HOST) as client:
            # Boots in safe read-only mirror mode by default
            st0 = client.get("/mirror/state").json()
            assert st0["live_send"] is False and st0["accessibility_missing"] is False

            # CSRF protected
            assert client.post("/mirror/send-mode", json={"enabled": True}).status_code == 403

            # Refuses to enable live send when macOS Accessibility permission is missing
            denied = client.post("/mirror/send-mode", json={"enabled": True}, headers=HEADERS).json()
            assert denied["ok"] is False and denied["live_send"] is False and denied["accessibility_missing"] is True
            assert bridge.monitor.sender is None

            # Grant Accessibility permission -> enables live send without editing .env or restarting!
            has_acc[0] = True
            armed = client.post(
                "/mirror/send-mode", json={"enabled": True, "allow_switch": True}, headers=HEADERS
            ).json()
            assert armed["ok"] is True and armed["live_send"] is True and armed["live_switch"] is True
            assert bridge.monitor.sender is sender and bridge.monitor.switch is switch_cb

            # Baseline frame then incoming question -> sends via PrivateSender after recheck!
            assert bridge.process_frame(make_frame("林晓", "旧消息"))["status"] == "idle"
            incoming = make_frame("林晓", "旧消息", "周六手捏陶多少钱？")
            recheck_frame[0] = incoming
            d_send = bridge.process_frame(incoming)
            assert d_send["status"] == "pending" and "168" in d_send["reply"]
            sender.send.assert_called_once()
            # No fake simReply bubble duplicated when live-sent; event log records 真机已发
            st_pending = client.get("/mirror/state").json()
            assert not any(m["simReply"] for m in st_pending["items"][0]["messages"])
            assert any(ev["label"] == "真机已发" for ev in st_pending["events"])

            # Next frame sees the real sent bubble -> confirmed!
            d_conf = bridge.process_frame(make_frame("林晓", "旧消息", "周六手捏陶多少钱？", ">" + d_send["reply"]))
            assert d_conf["status"] == "confirmed"

            # 1-click disarm back to safe mirror mode -> sender cleared, next reply stays simulator-only
            disarmed = client.post("/mirror/send-mode", json={"enabled": False}, headers=HEADERS).json()
            assert disarmed["ok"] is True and disarmed["live_send"] is False and disarmed["live_switch"] is False
            assert bridge.monitor.sender is None and bridge.monitor.switch is None
            d_sim = bridge.process_frame(
                make_frame("林晓", "旧消息", "周六手捏陶多少钱？", ">" + d_send["reply"], "营业时间是什么？")
            )
            assert d_sim["status"] == "draft" and "19:00" in d_sim["reply"]
            assert sender.send.call_count == 1  # Never called again after disarming!
            assert any(m["simReply"] for m in client.get("/mirror/state").json()["items"][0]["messages"])
    finally:
        bridge.stop()




