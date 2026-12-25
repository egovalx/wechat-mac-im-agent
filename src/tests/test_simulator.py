"""Tests never use desktop automation or real model endpoints."""

from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from starlette.websockets import WebSocketDisconnect

from src.action.chat_title import _title_area
from src.agent.settings import Settings
from src.agent.simulator import TabControls, TabSender, TabSession, simulator_app

HOST = "http://127.0.0.1"
ORIGIN = {"origin": HOST}


@pytest.mark.parametrize("width,expected", [(1, True), (2, True), (3, False), (15, False)])
def test_divider_width(width, expected):
    header = Image.new("L", (1000, 50), 240)
    header.paste(180, (315, 0, 315 + width, 50))
    result = _title_area(header)
    assert (result is not None) == expected
    header.paste(200, (350, 0, 351, 50))
    assert _title_area(header) is None


def test_unrelated_edges_are_not_a_stroke():
    header = Image.new("L", (1000, 50), 240)
    header.paste(220, (300, 0, 1000, 50))
    header.paste(200, (301, 0, 1000, 50))
    assert _title_area(header) is None


def test_local_settings_cannot_pick_up_desktop_environment(monkeypatch):
    monkeypatch.setenv("AGENT_API_KEY", "disabled")
    monkeypatch.setenv("AGENT_ALLOW_SEND", "1")
    monkeypatch.setenv("AGENT_CONTACTS", "非测试联系人")
    monkeypatch.setenv("AGENT_KNOWLEDGE", "/nonexistent")
    with TestClient(simulator_app(), base_url=HOST) as browser:
        assert browser.get("/mode").json() == {"model": "offline", "cloud": False, "mirror": False}
        rows = browser.get("/knowledge").json()
        assert len(rows) >= 20 and all("title" in r and "answer" in r for r in rows)
        assert not Settings.load(demo=True, isolated=True).key
    tab = TabSession(Mock())
    try:
        cfg = tab.monitor.agent.cfg
        assert not cfg.key and cfg.contacts == {"林晓", "陈屿"} and cfg.knowledge.name == "agent_demo.json"
        assert isinstance(tab.monitor.sender, TabSender)
        assert tab.monitor.agent.memory.db.execute("PRAGMA database_list").fetchone()[2] == ""
    finally:
        tab.close()


def test_restricted_automation():
    request = Mock(return_value=True)
    controls = TabControls(request)
    assert not controls.activate_app("WeChat")
    controls.set_clipboard_text("模拟内容")
    controls.run_applescript('keystroke "v" using command down')
    request.assert_called_once_with("paste", text="模拟内容")
    for fn in (controls.capture_screen, controls.send_keys, controls.run_applescript):
        with pytest.raises(RuntimeError):
            fn("unsupported")
    with pytest.raises(TypeError):
        TabSender(object())


def test_window_separation_origin_and_rooms():
    with TestClient(simulator_app(), base_url=HOST) as browser:
        client, control = browser.get("/"), browser.get("/control")
        assert 'id="wechat"' in client.text and "runner.js" not in client.text
        assert 'id="wechat"' not in control.text and "runner.js" in control.text
        assert browser.get("/", headers={"host": "outside.test"}).status_code == 400
        with pytest.raises(WebSocketDisconnect):
            with browser.websocket_connect("ws://127.0.0.1/session", headers={"origin": "https://outside.test"}):
                pass
        with browser.websocket_connect("ws://127.0.0.1/pair/client/main", headers=ORIGIN) as one:
            with browser.websocket_connect("ws://127.0.0.1/pair/control/main", headers=ORIGIN) as two:
                assert one.receive_json() == two.receive_json() == {"pair": True}
                two.send_json({"id": 1, "cmd": {"op": "read"}})
                assert one.receive_json()["cmd"]["op"] == "read"
                with browser.websocket_connect("ws://127.0.0.1/pair/control/main", headers=ORIGIN) as duplicate:
                    assert duplicate.receive()["code"] == 4001
            assert one.receive_json() == {"pair": False}
        with browser.websocket_connect("ws://127.0.0.1/session", headers=ORIGIN) as session:
            session.send_json({"action": "watch"})
            assert session.receive()["code"] == 1008


def test_cloud_requires_server_opt_in_and_transport_suite_stays_offline(monkeypatch):
    mock = Mock()
    mock.return_value.cfg.model = "test-model"
    monkeypatch.setattr("src.agent.simulator.LanguageModel", mock)
    spy = Mock(wraps=TabSession)
    monkeypatch.setattr("src.agent.simulator.TabSession", spy)
    local = simulator_app()
    mock.assert_not_called()
    with TestClient(local, base_url=HOST) as browser:
        assert browser.get("/mode?llm=1").json()["cloud"] is False
    with TestClient(simulator_app(llm=True), base_url=HOST) as browser:
        assert browser.get("/mode").json() == {"model": "test-model", "cloud": True, "mirror": False}
        with browser.websocket_connect("ws://127.0.0.1/session?offline=1", headers=ORIGIN) as ws:
            for question in ["你好", "一节课多少钱"]:
                ws.send_json({"action": "step"})
                assert ws.receive_json() == {"op": "read"}
                ws.send_json(
                    {
                        "ack": "read",
                        "data": {
                            "name": "林晓",
                            "scale": 1,
                            "bounds": [0, 0, 900, 700],
                            "rows": [],
                            "group": False,
                            "messages": [{"text": question, "self": False, "kind": "text"}],
                        },
                    }
                )
                assert ws.receive_json()["result"]["status"] == "idle"
        assert spy.call_args.args[-1] is None
        with browser.websocket_connect("ws://127.0.0.1/session", headers=ORIGIN) as ws:
            ws.send_json({"action": "step"})
            assert ws.receive_json() == {"op": "read"}
            ws.send_json({"ack": "invalid", "data": {}})
            assert ws.receive()["code"] == 1008
        assert spy.call_args.args[-1] is mock.return_value
    mock.return_value.assert_not_called()
