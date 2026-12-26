"""Tests for text, TXT/Markdown, DOCX Word ingestion, cloud LLM structuring, and simulator hot-reload."""

import base64
import io
import json
import zipfile
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from src.agent.engine import Agent, Event, LanguageModel, offline
from src.agent.ingest import (
    IMPORT_CHUNK_CHARS,
    _chunk_text,
    extract_docx_text,
    extract_file,
    merge_rows,
    sanitize_llm_rows,
    structure_offline,
    structure_with_llm,
)
from src.agent.memory import Memory
from src.agent.settings import Settings
from src.agent.simulator import simulator_app

HOST = "http://127.0.0.1"
HEADERS = {"origin": HOST, "x-sim-control": "1"}


def make_docx(paragraphs: list[str], table_rows: list[list[str]] = (), *, structured=False) -> bytes:
    w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    body_parts = []
    for index, p in enumerate(paragraphs):
        properties = '<w:pPr><w:pStyle w:val="Heading1"/></w:pPr>' if structured and index == 0 else ""
        body_parts.append(f"<w:p>{properties}<w:r><w:t>{p}</w:t></w:r></w:p>")
    if table_rows:
        rows_xml = []
        for index, row in enumerate(table_rows):
            cells_xml = "".join(f"<w:tc><w:p><w:r><w:t>{c}</w:t></w:r></w:p></w:tc>" for c in row)
            properties = "<w:trPr><w:tblHeader/></w:trPr>" if structured and index == 0 else ""
            rows_xml.append(f"<w:tr>{properties}{cells_xml}</w:tr>")
        body_parts.append("<w:tbl>" + "".join(rows_xml) + "</w:tbl>")
    xml = (
        f'<?xml version="1.0" encoding="UTF-8"?>'
        f'<w:document xmlns:w="{w}"><w:body>{"".join(body_parts)}</w:body></w:document>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", xml.encode("utf-8"))
    return buf.getvalue()


def test_docx_extraction_paragraphs_and_tables():
    raw = make_docx(
        ["【无线网络】", "店内提供免费 WiFi，名称 QingHe-Studio，前台扫码连网。"],
        table_rows=[["暑期夏令营", "每人 360 元", "含 3 件作品烧制"]],
    )
    text = extract_docx_text(raw)
    assert "QingHe-Studio" in text
    assert "暑期夏令营：每人 360 元，含 3 件作品烧制" in text

    rows = structure_offline(text)
    titles = [r["title"] for r in rows]
    assert "无线网络" in titles and "暑期夏令营" in titles
    camp = next(r for r in rows if r["title"] == "暑期夏令营")
    assert camp["unit_price"] == 360


def test_file_validation_and_encodings():
    gbk_bytes = "【会员储值】充 1000 送 120，不限课程使用。".encode("gb18030")
    text, direct = extract_file("notice.txt", gbk_bytes)
    assert direct is None and "会员储值" in text

    with pytest.raises(ValueError, match=r"\.docx"):
        extract_file("old.doc", b"legacy")
    with pytest.raises(ValueError, match="不是有效"):
        extract_file("broken.docx", b"not-a-zip")
    with pytest.raises(ValueError, match="无法读取 PDF"):
        extract_file("broken.pdf", b"not-a-pdf")
    with pytest.raises(ValueError, match="暂不支持"):
        extract_file("photo.png", b"png")


def test_cloud_word_extraction_retains_heading_and_table_columns():
    raw = make_docx(["课程手册", "价格下表为每人费用。"], [["课程", "时长", "单价"], ["手捏陶", "", "168 元"]], structured=True)
    text, direct = extract_file("handbook.docx", raw, preserve_structure=True)
    assert direct is None
    assert text.startswith("# 课程手册\n价格下表")
    assert "| 课程 | 时长 | 单价 |\n| --- | --- | --- |\n| 手捏陶 |  | 168 元 |" in text
    assert extract_file("handbook.docx", raw)[0].startswith("课程手册\n价格下表")


def test_cloud_llm_structuring_with_higher_token_budget():
    cfg = replace(Settings.load(demo=True, isolated=True), key="test", max_tokens=512)
    model = LanguageModel(cfg)
    model.client = Mock()
    payload = json.dumps(
        {
            "rows": [
                {
                    "title": "企业发票说明",
                    "question": "消费满多少可以开发票，需要提供什么信息？",
                    "keywords": ["发票", "开票", "电子发票", "抬头"],
                    "topic": ["发票", "开票"],
                    "answer": "消费满 500 元可开具增值税电子普通发票，需提供抬头、税号和邮箱。",
                    "verbatim": True,
                }
            ]
        },
        ensure_ascii=False,
    )
    model.client.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content=f"<think>整理</think>\n{payload}"))],
        usage=SimpleNamespace(total_tokens=980),
    )
    rows = structure_with_llm("消费满 500 元可开具增值税电子普通发票，需提供抬头、税号和邮箱。", model, existing_titles={"课程费用"})
    assert len(rows) == 1 and rows[0]["title"] == "企业发票说明" and rows[0]["verbatim"] is True
    assert model.client.chat.completions.create.call_args.kwargs["max_tokens"] >= 4096


def test_long_import_keeps_faq_pairs_and_preserves_every_source_character():
    faq = "Q: 取消预约要提前多久？\n\nA: 最晚应在开课前 24 小时取消。"
    code = "```text\n# 这是代码内的标题\n| 示例 |\n```"
    filler = "请先阅读这个章节的适用范围。" * 9
    source = f"# 工作室手册\n## 预约须知\n{filler}\n\n{faq}\n\n{code}\n\n## 售后须知\n" + "无标点正文" * 85

    chunks = _chunk_text(source, limit=120)

    assert "".join(chunk.text for chunk in chunks) == source
    assert all(0 < len(chunk.text) <= 120 for chunk in chunks)
    assert next(chunk.headings for chunk in chunks if faq in chunk.text) == ("工作室手册", "预约须知")
    assert any(code in chunk.text for chunk in chunks)
    assert chunks[-1].headings == ("工作室手册", "售后须知")


def test_long_markdown_import_uses_table_context_and_answers_from_original_row(monkeypatch):
    header = "| 业务事项 | 办理口径（示例金额 999 元） |"
    invoice = "满 500 元可开具电子普通发票。"
    table_rows = [f"| 参考事项 {n} | 具体办理说明请前往工作室前台查阅。 |" for n in range(110)]
    document = "\n".join(["# 工作室手册", "## 前台服务", header, "| --- | --- |", *table_rows, f"| 企业发票说明 | {invoice} |"])
    model = Mock(cfg=SimpleNamespace(model="test-structuring"), usage=SimpleNamespace(calls=0, tokens=0))

    def structure(_prompt, payload, *, max_tokens):
        chunk = payload["待整理文案"]
        assert len(chunk) <= IMPORT_CHUNK_CHARS and max_tokens == 4096
        if invoice not in chunk:
            return {"rows": []}
        assert payload["片段开头的上文"] == {"章节标题": ("工作室手册", "前台服务"), "表头": header}
        assert header not in chunk
        row = {"title": "企业发票说明", "keywords": ["开票", "发票"], "answer": invoice}
        return {"rows": [
            {**row, "title": "错误的金额", "answer": "满 999 元可开具电子普通发票。"},
            {**row, "title": "拼接的原文", "source_excerpt": f"{header}\n{invoice}"},
            {**row, "source_excerpt": invoice},
        ]}

    model._json.side_effect = structure
    monkeypatch.setattr("src.agent.simulator.LanguageModel", lambda _: model)
    payload = {"filename": "handbook.md", "content_b64": base64.b64encode(document.encode()).decode(), "use_llm": True}
    cfg = Settings.load(demo=True, isolated=True)
    with TestClient(simulator_app(llm=True), base_url=HOST) as client:
        parsed = client.post("/knowledge/parse", json=payload, headers=HEADERS)
        assert parsed.status_code == 200
        rows = parsed.json()["rows"]
        assert [(row["title"], row["source_excerpt"]) for row in rows] == [("企业发票说明", invoice)]
        applied = client.post("/knowledge/apply", json={"rows": rows, "mode": "append"}, headers=HEADERS)
        assert applied.status_code == 200 and applied.json()["added"] == 1
        memory = Memory(":memory:")
        try:
            agent = Agent(cfg, memory, offline)
            agent.rows = client.get("/knowledge").json()
            reply = agent.handle(Event("invoice", "林晓", "消费满 500 能开发票吗？"), demo=True)
            assert reply.sources == ["企业发票说明"] and invoice in reply.reply
        finally:
            memory.db.close()


def test_merge_rows_prunes_superseded_unavailable_and_enables_retrieval():
    cfg = Settings.load(demo=True, isolated=True)
    mem = Memory(":memory:")
    agent = Agent(cfg, mem, offline)
    # Before importing invoice policy, invoice is blocked as missing
    assert agent.handle(Event("1", "林晓", "满 500 能开发票吗？"), demo=True).mode == "missing"

    new_rows = structure_offline(
        "【企业发票说明】体验课消费满 500 元可开具增值税电子普通发票，需要提供公司抬头、税号和接收邮箱。\n\n"
        "【无线网络】店内提供免费 WiFi（无线网），名称为 QingHe-Studio，密码前台扫码获取。"
    )
    merged, stats = merge_rows(agent.rows, new_rows, mode="append")
    assert stats["added"] == 2
    agent.rows = merged

    inv = agent.handle(Event("2", "林晓", "消费满 500 能开发票吗？"), demo=True)
    assert inv.mode == "answer" and inv.sources == ["企业发票说明"] and "电子普通发票" in inv.reply

    wifi = agent.handle(Event("3", "林晓", "店内无线网密码是多少？"), demo=True)
    assert wifi.mode == "answer" and wifi.sources == ["无线网络"] and "QingHe-Studio" in wifi.reply
    mem.db.close()


def test_import_rejects_unsupported_numbers_and_keeps_verified_source():
    original = "拉坯体验课每人 228 元，周六开课。"
    row = {
        "title": "拉坯收费",
        "keywords": ["拉坯"],
        "subject": "拉坯体验课",
        "answer": original,
        "source_excerpt": original,
        "unit_price": 228,
    }
    stored = sanitize_llm_rows([row], source=original)[0]
    assert stored["source_excerpt"] == original and stored["subject"] == row["subject"]
    with pytest.raises(ValueError, match="缺少有效"):
        sanitize_llm_rows([{**row, "answer": "每人 99 元。"}], source=original)
    with pytest.raises(ValueError, match="不同的每人单价"):
        merge_rows([stored], [{**stored, "title": "拉坯新价", "unit_price": 248}])


def test_simulator_kb_upload_endpoints_and_csrf_guard():
    raw_docx = make_docx(["【免费茶水】店内提供免费洛神花茶和温水，欢迎自取。"])
    b64 = base64.b64encode(raw_docx).decode("ascii")

    with TestClient(simulator_app(), base_url=HOST) as client:
        # Mutating endpoints reject missing CSRF header / origin
        assert client.post("/knowledge/parse", json={"text": "测试"}).status_code == 403
        assert client.post("/knowledge/reset", json={}).status_code == 403

        parsed = client.post(
            "/knowledge/parse",
            json={"filename": "faq.docx", "content_b64": b64, "use_llm": True},
            headers=HEADERS,
        )
        assert parsed.status_code == 200
        body = parsed.json()
        assert body["engine"] == "offline" and body["source"] == "faq.docx"
        assert body["rows"][0]["title"] == "免费茶水"

        applied = client.post(
            "/knowledge/apply",
            json={"rows": body["rows"], "mode": "append"},
            headers=HEADERS,
        )
        assert applied.status_code == 200 and applied.json()["added"] == 1
        assert any(r["title"] == "免费茶水" for r in client.get("/knowledge").json())

        reset = client.post("/knowledge/reset", json={}, headers=HEADERS)
        assert reset.status_code == 200
        assert not any(r["title"] == "免费茶水" for r in client.get("/knowledge").json())


def test_mirror_mode_kb_apply_persists_and_reloads_on_restart(tmp_path, monkeypatch):
    import src.agent.mirror as mirror_module
    import src.agent.simulator as simulator_module
    from src.agent.knowledge import knowledge as load_rows
    from src.agent.mirror import MirrorBridge
    from src.agent.whitelist import WhitelistStore

    demo_path = Settings.load(demo=True, isolated=True).knowledge
    demo_rows = load_rows(demo_path)
    monkeypatch.setattr(simulator_module, "ROOT", tmp_path)
    monkeypatch.setattr(mirror_module, "ROOT", tmp_path)
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "agent_demo.json").write_text(demo_path.read_text("utf-8"), encoding="utf-8")

    class StubMirror:
        model = None
        cfg = SimpleNamespace(knowledge=None)  # .env 没配 AGENT_KNOWLEDGE

        def __init__(self):
            self.agent = SimpleNamespace(rows=[dict(r) for r in demo_rows])
            self.updated: list[dict] = []

        def set_rows(self, rows):
            self.updated = rows

    cfg = replace(Settings.load(demo=True, isolated=True), knowledge=None)
    wl = WhitelistStore(tmp_path / "wl.json", seed={"林晓"})
    # 没上传过：仍回退到 22 条示例知识库
    before = MirrorBridge(cfg, whitelist=wl, memory=Memory(":memory:"))
    assert len(before.agent.rows) == len(demo_rows)
    before.memory.db.close()

    stub = StubMirror()
    with TestClient(simulator_app(mirror=stub), base_url=HOST) as client:
        assert client.get("/mode").json()["mirror"] is True
        parsed = client.post(
            "/knowledge/parse",
            json={"text": "【免费停车】店门口有 3 个免费车位，先到先得。"},
            headers=HEADERS,
        )
        assert parsed.status_code == 200
        applied = client.post(
            "/knowledge/apply", json={"rows": parsed.json()["rows"], "mode": "append"}, headers=HEADERS
        )
        assert applied.status_code == 200
        assert applied.json()["saved"] == "private/knowledge.json"
        assert any(r["title"] == "免费停车" for r in client.get("/knowledge").json())

    saved = tmp_path / "private" / "knowledge.json"
    assert saved.exists()
    stored = json.loads(saved.read_text("utf-8"))
    assert any(r["title"] == "免费停车" for r in stored)
    assert len(stub.updated) == len(stored) == len(demo_rows) + 1

    # 重启（AGENT_KNOWLEDGE 为空）：优先加载控制台上传保存的知识库，而不是示例库
    after = MirrorBridge(cfg, whitelist=wl, memory=Memory(":memory:"))
    try:
        assert any(r["title"] == "免费停车" for r in after.agent.rows)
    finally:
        after.memory.db.close()

    # 示例模拟器（非 mirror）保持内存热更新，不落盘
    with TestClient(simulator_app(), base_url=HOST) as client:
        parsed = client.post("/knowledge/parse", json={"text": "【免费停车】店门口有 3 个免费车位。"}, headers=HEADERS)
        res = client.post("/knowledge/apply", json={"rows": parsed.json()["rows"], "mode": "append"}, headers=HEADERS)
        assert res.status_code == 200 and res.json()["saved"] == ""
