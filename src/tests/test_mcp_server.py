"""Tests for Zhihui standard MCP Server (JSON-RPC 2.0, tools, resources, stdio subprocess, Streamable HTTP)."""

import io
import json
import subprocess
import sys
import zipfile
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

from fastapi.testclient import TestClient

from src.agent.mcp_server import SERVER_NAME, ZhihuiMCPServer, mcp_http_app
from src.agent.memory import Memory
from src.agent.settings import ROOT, Settings
from src.agent.whitelist import WhitelistStore
from src.models.base import ActionResult, ChatListItem, ChatMessage, PerceptionResult, Rect, SenderType


def _make_docx(path: Path, paragraphs: list[str]) -> Path:
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    xml = f'<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>{body}</w:body></w:document>'
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("word/document.xml", xml)
    return path


def _make_server(tmp_path: Path, *, allow_send=False, screen_ok=True, control_ok=True, sender=None, reader=None):
    cfg = replace(Settings.load(demo=True, isolated=True), allow_send=allow_send)
    wl = WhitelistStore(tmp_path / "whitelist.json", seed={"林晓"})
    kb_path = tmp_path / "knowledge.json"
    kb_path.write_text((ROOT / "config" / "agent_demo.json").read_text("utf-8"), encoding="utf-8")
    return ZhihuiMCPServer(
        cfg,
        whitelist=wl,
        memory=Memory(":memory:"),
        allow_send=allow_send,
        knowledge_path=kb_path,
        sender_factory=(lambda: sender) if sender is not None else None,
        reader_factory=(lambda: reader) if reader is not None else None,
        permission_check=lambda: (screen_ok, control_ok, "4.2.2"),
    )


def test_mcp_protocol_lifecycle_tools_and_resources(tmp_path):
    server = _make_server(tmp_path)
    try:
        # 1. initialize + version negotiation
        init = server.handle_message(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}}
        )
        assert init["result"]["protocolVersion"] == "2025-03-26"
        assert init["result"]["serverInfo"]["name"] == SERVER_NAME
        assert "tools" in init["result"]["capabilities"] and "resources" in init["result"]["capabilities"]

        # 2. notifications return None (must never emit a JSON-RPC reply)
        assert server.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None

        # 3. ping, tools/list, resources/list, resources/templates/list
        assert server.handle_message({"jsonrpc": "2.0", "id": 2, "method": "ping"})["result"] == {}
        tools = server.handle_message({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})["result"]["tools"]
        names = {t["name"] for t in tools}
        assert {
            "generate_reply",
            "read_active_wechat_chat",
            "send_wechat_reply",
            "list_whitelist",
            "update_whitelist",
            "search_knowledge",
            "import_knowledge",
            "get_contact_memory",
            "clear_contact_memory",
            "get_runtime_status",
        }.issubset(names)

        res_list = server.handle_message({"jsonrpc": "2.0", "id": 4, "method": "resources/list"})["result"]["resources"]
        assert {r["uri"] for r in res_list} == {"zhihui://status", "zhihui://whitelist", "zhihui://knowledge"}
        tpl_list = server.handle_message({"jsonrpc": "2.0", "id": 5, "method": "resources/templates/list"})["result"][
            "resourceTemplates"
        ]
        assert tpl_list[0]["uriTemplate"] == "zhihui://contacts/{chat}/memory"

        # 4. Error codes
        assert server.handle_message({"jsonrpc": "2.0", "id": 6, "method": "no/such"})["error"]["code"] == -32601
        assert server.handle_message({"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "bad"}})[
            "error"
        ]["code"] == -32602
        assert server.handle_message({"bad": True})["error"]["code"] == -32600
    finally:
        server.close()


def test_mcp_reply_memory_whitelist_and_knowledge_import(tmp_path):
    server = _make_server(tmp_path)
    try:
        # Preview reply (save_memory=False) does NOT pollute SQLite
        r1 = server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 10,
                "method": "tools/call",
                "params": {"name": "generate_reply", "arguments": {"chat": "林晓", "text": "以后叫我小满"}},
            }
        )["result"]
        assert r1["isError"] is False and "小满" in r1["structuredContent"]["reply"]
        mem0 = server.handle_message(
            {
                "jsonrpc": "2.0",
                "id": 11,
                "method": "tools/call",
                "params": {"name": "get_contact_memory", "arguments": {"chat": "林晓"}},
            }
        )["result"]["structuredContent"]
        assert mem0["facts"] == {} and mem0["turns"] == []

        # Saving turns enables multi-turn price calculation + resource read
        server.call_tool("generate_reply", {"chat": "林晓", "text": "以后叫我小满", "save_memory": True})
        server.call_tool("generate_reply", {"chat": "林晓", "text": "手捏陶多少钱？", "save_memory": True})
        follow, err = server.call_tool("generate_reply", {"chat": "林晓", "text": "那我们俩呢？", "save_memory": True})
        assert not err and "336" in follow["reply"]

        res_mem = server.read_resource("zhihui://contacts/%E6%9E%97%E6%99%93/memory")
        mem_data = json.loads(res_mem["contents"][0]["text"])
        assert mem_data["facts"] == {"称呼": "小满"} and len(mem_data["turns"]) == 3

        # Clear memory
        cleared, err = server.call_tool("clear_contact_memory", {"chat": "林晓"})
        assert not err and cleared["ok"] is True
        mem_after, _ = server.call_tool("get_contact_memory", {"chat": "林晓"})
        assert mem_after["facts"] == {} and mem_after["turns"] == []

        # Whitelist add / reject group / OCR dash dedupe / remove
        wl_add, err = server.call_tool("update_whitelist", {"action": "add", "name": "昱垚-changl"})
        assert not err and "昱垚-changl" in wl_add["contacts"]
        wl_dup, err = server.call_tool("update_whitelist", {"action": "add", "name": "昱垚--changl"})
        assert not err and wl_dup["changed"] is False
        _, is_err = server.call_tool("update_whitelist", {"action": "add", "name": "产品群 (8)"})
        assert is_err is True

        # Knowledge search & .docx import with hot-reload
        docx = _make_docx(
            tmp_path / "wifi.docx",
            ["【无线网络】店内提供免费高速 WiFi，网络名 QingHe-Guest，前台扫码连网。"],
        )
        imp, err = server.call_tool("import_knowledge", {"file_path": str(docx), "mode": "append", "use_llm": False})
        assert not err and imp["added"] == 1
        found, err = server.call_tool("search_knowledge", {"query": "WiFi 密码", "top_k": 3})
        assert not err and any("QingHe-Guest" in r["answer"] for r in found["matches"])
    finally:
        server.close()


def test_mcp_send_safety_gates_and_read_active_chat(tmp_path):
    mock_sender = Mock()
    mock_sender.send.return_value = ActionResult(True)
    mock_reader = Mock()
    mock_reader.perceive.return_value = PerceptionResult(
        "陌生访客",
        [ChatMessage("你好，营业时间？", "陌生访客", SenderType.OTHER, "陌生访客")],
        [ChatListItem("陌生访客", "你好，营业时间？", "1", "16:20", Rect(5, 10, 100, 50))],
        "",
        is_group=False,
        scale_factor=2,
        window_rect=Rect(0, 0, 800, 640),
        debug_info={"test": True},
    )

    # 1. Read-only server (allow_send=False)
    server = _make_server(tmp_path, allow_send=False, sender=mock_sender, reader=mock_reader)
    try:
        # Read-only active chat snapshot notes stranger candidate automatically
        snap, err = server.call_tool("read_active_wechat_chat", {"limit": 10})
        assert not err and snap["ok"] is True and snap["active_chat"] == "陌生访客" and snap["whitelisted"] is False
        wl, _ = server.call_tool("list_whitelist", {})
        assert any(c["name"] == "陌生访客" for c in wl["candidates"])

        # send_wechat_reply default dry_run=True never touches sender
        dry, err = server.call_tool("send_wechat_reply", {"chat": "林晓", "text": "好的，收到"})
        assert not err and dry["status"] == "dry_run" and dry["allowed"] is True
        mock_sender.send.assert_not_called()

        # Non-whitelist blocked even in dry_run
        blk, err = server.call_tool("send_wechat_reply", {"chat": "陌生访客", "text": "你好"})
        assert not err and blk["status"] == "blocked"

        # dry_run=False blocked when server started without --allow-send
        blk2, err = server.call_tool("send_wechat_reply", {"chat": "林晓", "text": "好的", "dry_run": False})
        assert not err and blk2["status"] == "blocked"
        mock_sender.send.assert_not_called()
    finally:
        server.close()

    # 2. Armed server (allow_send=True) still requires macOS control permission
    server_no_perm = _make_server(tmp_path, allow_send=True, control_ok=False, sender=mock_sender)
    try:
        blk3, err = server_no_perm.call_tool("send_wechat_reply", {"chat": "林晓", "text": "好的", "dry_run": False})
        assert not err and blk3["status"] == "blocked" and "控制权限" in blk3["reason"]
        mock_sender.send.assert_not_called()
    finally:
        server_no_perm.close()

    # 3. Armed server with control permission sends via PrivateSender
    server_live = _make_server(tmp_path, allow_send=True, control_ok=True, sender=mock_sender)
    try:
        sent, err = server_live.call_tool("send_wechat_reply", {"chat": "林晓", "text": "好的，周六见", "dry_run": False})
        assert not err and sent["status"] == "pending"
        mock_sender.send.assert_called_once_with("好的，周六见", chat_name="林晓")
    finally:
        server_live.close()


def test_mcp_stdio_and_streamable_http_transports(tmp_path):
    server = _make_server(tmp_path)
    try:
        # In-process stdio round-trip (including batch + notification + parse error)
        raw_in = "\n".join(
            [
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}}),
                json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                "not-json",
                json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_runtime_status"}}),
            ]
        ) + "\n"
        out = io.StringIO()
        server.serve_stdio(stdin=io.StringIO(raw_in), stdout=out)
        lines = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
        assert len(lines) == 3  # notification produced no output
        assert lines[0]["id"] == 1 and lines[1]["error"]["code"] == -32700
        assert lines[2]["result"]["structuredContent"]["server"] == SERVER_NAME

        # Streamable HTTP with Bearer token auth
        with TestClient(mcp_http_app(server, token="demo-secret"), base_url="http://127.0.0.1") as client:
            assert client.get("/health").json()["ok"] is True
            assert client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 401
            headers = {"Authorization": "Bearer demo-secret"}
            assert client.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}, headers=headers).status_code == 202
            res = client.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 9, "method": "resources/read", "params": {"uri": "zhihui://status"}},
                headers=headers,
            )
            assert res.status_code == 200
            status_payload = json.loads(res.json()["result"]["contents"][0]["text"])
            assert status_payload["server"] == SERVER_NAME and status_payload["knowledge_count"] >= 20
    finally:
        server.close()

    # Real CLI subprocess stdio smoke test: verifies stdout contains ONLY clean JSON-RPC lines
    proc = subprocess.run(
        [sys.executable, str(ROOT / "run_agent.py"), "mcp"],
        input=(
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}})
            + "\n"
            + json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "search_knowledge", "arguments": {"query": "拉坯"}}})
            + "\n"
        ),
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
    )
    out_lines = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    assert len(out_lines) == 2
    assert out_lines[0]["result"]["serverInfo"]["name"] == SERVER_NAME
    assert out_lines[1]["result"]["isError"] is False
    assert any("拉坯" in r["title"] for r in out_lines[1]["result"]["structuredContent"]["matches"])
