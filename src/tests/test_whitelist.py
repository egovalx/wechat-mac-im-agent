"""Tests for zero-restart WhitelistStore, standalone whitelist web UI, and simulator hot whitelist."""

import pytest
from fastapi.testclient import TestClient

from src.agent.simulator import simulator_app
from src.agent.whitelist import WhitelistStore, valid_private_contact
from src.agent.whitelist_ui import whitelist_app

HOST = "http://127.0.0.1"


def test_whitelist_store_atomic_hot_reload_across_instances(tmp_path):
    path = tmp_path / "whitelist.json"
    watcher = WhitelistStore(path, seed={"林晓"})
    cli = WhitelistStore(path)

    assert watcher.current() == frozenset({"林晓"})
    assert watcher.note_candidate("王五", "你好，想咨询一下") is True
    assert watcher.note_candidate("王五", "第二条") is False

    # External CLI / UI adds 王五 while watcher is running -> watcher hot-reloads without restart
    res = cli.add("王五")
    assert res["added"] is True
    assert watcher.current() == frozenset({"林晓", "王五"})
    assert watcher.snapshot()["candidates"] == []

    # Remove 王五 dynamically
    res2 = cli.remove("王五")
    assert res2["removed"] is True
    assert watcher.current() == frozenset({"林晓"})


@pytest.mark.parametrize("bad", ["", "   ", "青禾工作室 (6)", "服务号", "文件传输助手", "昵称太长被截断…"])
def test_valid_private_contact_rejects_groups_and_system_chats(bad):
    with pytest.raises(ValueError):
        valid_private_contact(bad)


def test_standalone_whitelist_web_ui_and_csrf_guard(tmp_path):
    store = WhitelistStore(tmp_path / "whitelist.json", seed={"林晓"})
    store.note_candidate("陌生访客", "你好")
    headers = {"origin": HOST, "x-whitelist-ui": "1"}

    with TestClient(whitelist_app(store), base_url=HOST) as client:
        assert client.get("/").status_code == 200
        assert client.post("/api/whitelist/add", json={"name": "陌生访客"}).status_code == 403
        assert client.post("/api/whitelist/add", json={"name": "设计群 (8)"}, headers=headers).status_code == 400

        added = client.post("/api/whitelist/add", json={"name": "陌生访客"}, headers=headers)
        assert added.status_code == 200
        assert "陌生访客" in added.json()["contacts"]
        assert added.json()["candidates"] == []

        removed = client.post("/api/whitelist/remove", json={"name": "陌生访客"}, headers=headers)
        assert removed.status_code == 200
        assert "陌生访客" not in removed.json()["contacts"]


def test_simulator_dynamic_whitelist_endpoints():
    headers = {"origin": HOST, "x-sim-control": "1"}
    with TestClient(simulator_app(), base_url=HOST) as client:
        assert client.post("/contacts/add", json={"name": "陌生访客"}).status_code == 403
        initial = client.get("/contacts").json()
        assert set(initial["contacts"]) == {"林晓", "陈屿"}

        added = client.post("/contacts/add", json={"name": "陌生访客"}, headers=headers)
        assert added.status_code == 200 and "陌生访客" in added.json()["contacts"]

        removed = client.post("/contacts/remove", json={"name": "陌生访客"}, headers=headers)
        assert removed.status_code == 200 and "陌生访客" not in removed.json()["contacts"]

        assert client.post("/contacts/add", json={"name": "青禾工作室 (6)"}, headers=headers).status_code == 400
        reset = client.post("/contacts/reset", json={}, headers=headers)
        assert reset.status_code == 200 and set(reset.json()["contacts"]) == {"林晓", "陈屿"}


def test_ocr_dash_and_dot_jitter_deduplicates_whitelist_without_loosening_identity(tmp_path):
    from src.agent.whitelist import contact_key, matches_whitelist

    assert (
        contact_key("昱垚-changl")
        == contact_key("昱垚--changl")
        == contact_key("昱垚—changl")
        == contact_key("昱垚 - changl")
        == contact_key("昱垚 -changl")
    )
    assert contact_key("🌙林晓") == contact_key("林晓")
    assert contact_key("👊棕西2025级1班") == contact_key("棕西 2025级 1班")
    assert contact_key("🌙") == "🌙"
    assert contact_key("林晓") != contact_key("林晓二号")
    assert contact_key("Alice Smith") != contact_key("AliceSmith")

    store = WhitelistStore(tmp_path / "wl.json", seed={"昱垚--changl"})
    assert matches_whitelist("昱垚-changl", store.current()) is True
    assert matches_whitelist("昱垚—changl", store.current()) is True
    assert matches_whitelist("昱垚 -changl", store.current()) is True
    assert matches_whitelist("林晓二号", {"林晓"}) is False
    # Adding OCR dash variant does NOT create a duplicate entry or candidate
    assert store.note_candidate("昱垚-changl", "测试") is False
    res = store.add("昱垚-changl")
    assert res["added"] is False and len(store.snapshot()["contacts"]) == 1

