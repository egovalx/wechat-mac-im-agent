"""Standard Model Context Protocol (MCP) server for Zhihui WeChat AI Agent.

Exposes Zhihui's whitelist, knowledge base, memory, reply generation, read-only WeChat
perception, and strictly gated live sending to external AI clients (Claude Desktop,
Cursor, Antigravity, Windsurf, custom agents) over stdio or loopback Streamable HTTP.

Zero extra third-party dependencies beyond requirements-agent.txt (stdlib + FastAPI).
"""

from __future__ import annotations

import ctypes
import hmac
import json
import logging
import os
import platform
import plistlib
import sys
import tempfile
import threading
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any, Callable
from urllib.parse import unquote
from uuid import uuid4

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .engine import Agent, Event, LanguageModel, ModelError, offline
from .ingest import (
    MAX_UPLOAD_BYTES,
    extract_file,
    merge_rows,
    structure_offline,
    structure_with_llm_with_usage,
)
from .knowledge import compact, knowledge as load_knowledge, local_plan
from .memory import Memory
from .settings import ROOT, Settings
from .whitelist import WhitelistStore, canonical_contact, matches_whitelist, valid_private_contact

SERVER_NAME = "zhihui-wechat-agent"
SERVER_VERSION = "1.0.0"
SUPPORTED_PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL = "2025-03-26"

SERVER_INSTRUCTIONS = (
    "知回（Zhihui）个人微信 AI Agent MCP 服务。默认保守安全："
    "1) generate_reply 默认仅预览草稿不污染记忆；"
    "2) send_wechat_reply 默认 dry_run=true 仅校验不发送，真实发送需显式 dry_run=false 且服务端开启 --allow-send，"
    "且严格仅限白名单私聊并校验前台标题与草稿；"
    "3) 白名单与知识库修改均原子落盘，与运行中的 watch / mirror 实时热同步。"
)


def _check_macos_permissions() -> tuple[bool, bool, str]:
    screen_ok = False
    control_ok = False
    wechat_ver = "未安装或未找到"
    try:
        info = Path("/Applications/WeChat.app/Contents/Info.plist")
        if info.exists():
            wechat_ver = str(plistlib.loads(info.read_bytes()).get("CFBundleShortVersionString", wechat_ver))
    except Exception:
        pass
    try:
        import Quartz

        screen_ok = bool(Quartz.CGPreflightScreenCaptureAccess())
    except Exception:
        pass
    try:
        access = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        access.AXIsProcessTrusted.restype = ctypes.c_bool
        control_ok = bool(access.AXIsProcessTrusted())
    except Exception:
        pass
    return screen_ok, control_ok, wechat_ver


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".kb-", suffix=".tmp")
    try:
        os.chmod(tmp, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except Exception:
        Path(tmp).unlink(missing_ok=True)
        raise


class ZhihuiMCPServer:
    """MCP JSON-RPC 2.0 server wrapping Zhihui's core engine, memory, whitelist, and KB."""

    def __init__(
        self,
        cfg: Settings,
        *,
        whitelist: WhitelistStore | None = None,
        memory: Memory | None = None,
        model=None,
        allow_send: bool = False,
        knowledge_path: Path | None = None,
        mirror_url: str = "",
        reader_factory: Callable[[], object] | None = None,
        sender_factory: Callable[[], object] | None = None,
        permission_check: Callable[[], tuple[bool, bool, str]] | None = None,
    ):
        self.base_cfg = cfg
        self.allow_send = bool(allow_send or cfg.allow_send)
        self.whitelist = whitelist or WhitelistStore(ROOT / "data" / "agent" / "whitelist.json", seed=cfg.contacts)
        self.db_path = ROOT / "data" / "agent" / "mirror.db" if memory is None else Path(":memory:")
        self.memory = memory or Memory(self.db_path)
        self.model = model
        self.mirror_url = (mirror_url or "").rstrip("/")
        self._reader_factory = reader_factory
        self._sender_factory = sender_factory
        self._permission_check = permission_check
        self._lock = threading.Lock()

        # Resolve knowledge read/write paths without ever mutating tracked config/agent_demo.json
        demo_kb = ROOT / "config" / "agent_demo.json"
        default_private_kb = ROOT / "private" / "knowledge.json"
        if knowledge_path is not None:
            self.knowledge_read_path = knowledge_path
            self.knowledge_write_path = knowledge_path
        elif cfg.knowledge is not None:
            self.knowledge_read_path = cfg.knowledge
            self.knowledge_write_path = cfg.knowledge
        elif default_private_kb.exists():
            self.knowledge_read_path = default_private_kb
            self.knowledge_write_path = default_private_kb
        else:
            self.knowledge_read_path = demo_kb
            self.knowledge_write_path = default_private_kb

        self._kb_mtime_ns = -1
        self.cfg = replace(cfg, allow_send=self.allow_send, contacts=self.whitelist.current())
        self.agent = Agent(self.cfg, self.memory, model or offline)
        self._reload_knowledge_locked(force=True)

    def close(self) -> None:
        self.memory.db.close()

    def _reload_knowledge_locked(self, *, force: bool = False) -> None:
        path = self.knowledge_write_path if self.knowledge_write_path.exists() else self.knowledge_read_path
        if not path.exists():
            if force:
                self.agent.rows = []
            return
        try:
            mtime = path.stat().st_mtime_ns
        except OSError:
            return
        if not force and mtime == self._kb_mtime_ns:
            return
        self.agent.rows = load_knowledge(path)
        self._kb_mtime_ns = mtime
        if isinstance(self.model, LanguageModel):
            self.model.index_knowledge(self.agent.rows)

    def _sync_state_locked(self) -> None:
        latest = self.whitelist.current()
        if latest != self.agent.cfg.contacts:
            self.agent.cfg = replace(self.agent.cfg, contacts=latest)
        self._reload_knowledge_locked()

    def _permissions(self) -> tuple[bool, bool, str]:
        if self._permission_check is not None:
            return self._permission_check()
        return _check_macos_permissions()

    # ------------------------------------------------------------------
    # MCP Schema Definitions (Tools & Resources)
    # ------------------------------------------------------------------

    @staticmethod
    def tool_definitions() -> list[dict]:
        return [
            {
                "name": "generate_reply",
                "description": (
                    "使用知回完整决策链路（白名单/垃圾词/敏感词拦截 → 两阶段知识库检索 → 本地精确算账 → 原文保真与数值核验）"
                    "为指定私聊来信生成拟人化回复草稿。默认 save_memory=false，不写入记忆也不发送真机微信。"
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "chat": {"type": "string", "description": "私聊联系人完整备注名（须在白名单内）"},
                        "text": {"type": "string", "description": "对方发来的消息正文"},
                        "kind": {
                            "type": "string",
                            "enum": ["text", "voice", "file", "image"],
                            "default": "text",
                            "description": "消息类型，非 text 类型会触发附件待解析拦截",
                        },
                        "save_memory": {
                            "type": "boolean",
                            "default": False,
                            "description": "是否将该轮问答写入该联系人的本地长期/短期记忆，默认 false",
                        },
                    },
                    "required": ["chat", "text"],
                },
                "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
            },
            {
                "name": "read_active_wechat_chat",
                "description": (
                    "只读获取当前 Mac 微信窗口的聊天会话、最近消息与侧栏摘要（绝不点击、输入或操作微信）。"
                    "若配置了 mirror_url 则直接读取镜像服务；否则使用单次只读截图识别。"
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "limit": {
                            "type": "integer",
                            "minimum": 1,
                            "maximum": 60,
                            "default": 20,
                            "description": "最多返回最近多少条消息",
                        }
                    },
                },
                "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
            },
            {
                "name": "send_wechat_reply",
                "description": (
                    "向白名单内的真机微信私聊发送一条文本消息。默认 dry_run=true（仅做白名单、私聊与安全规则校验，不实际发送）。"
                    "仅当 dry_run=false 且服务端显式开启 --allow-send 与 macOS 控制权限时，才经由 PrivateSender 执行安全粘贴发送。"
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "chat": {"type": "string", "description": "目标私聊联系人完整备注名（须在白名单内）"},
                        "text": {"type": "string", "description": "要发送的纯文本内容（1 到 600 字）"},
                        "dry_run": {
                            "type": "boolean",
                            "default": True,
                            "description": "试运行开关：true 仅校验不发送（默认），false 执行真机发送",
                        },
                    },
                    "required": ["chat", "text"],
                },
                "annotations": {"readOnlyHint": False, "destructiveHint": True, "openWorldHint": True},
            },
            {
                "name": "list_whitelist",
                "description": "查看当前生效的私聊白名单列表，以及近期检测到的白名单外待放行私聊候选。",
                "inputSchema": {"type": "object", "properties": {}},
                "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
            },
            {
                "name": "update_whitelist",
                "description": "零重启热更新私聊白名单（加入或移出联系人），自动拒绝群聊/系统号并对 OCR 连字符/Emoji 抖动去重。",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["add", "remove"], "description": "add 加入 / remove 移出"},
                        "name": {"type": "string", "description": "私聊联系人完整备注名"},
                    },
                    "required": ["action", "name"],
                },
                "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
            },
            {
                "name": "search_knowledge",
                "description": "按关键词或问句检索当前生效的本地业务知识库条目（含单价、时长与原文保真标记）。",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "检索问句或关键词"},
                        "top_k": {
                            "type": "integer",
                            "minimum": 1,
                            "maximum": 10,
                            "default": 5,
                            "description": "返回最多几条匹配资料",
                        },
                    },
                    "required": ["query"],
                },
                "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
            },
            {
                "name": "import_knowledge",
                "description": (
                    "将原始文案、本地文档路径（.docx/.pdf/.txt/.md/.json）或结构化条目整理并热更新到知识库文件。"
                    "支持调用云端大模型智能拆解或离线规则拆解，追加或替换并立即生效。"
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "mode": {
                            "type": "string",
                            "enum": ["append", "replace"],
                            "default": "append",
                            "description": "append 追加合并（按标题去重更新）/ replace 整体替换",
                        },
                        "raw_text": {"type": "string", "description": "直接粘贴的任意业务说明、价格表或客服话术"},
                        "file_path": {"type": "string", "description": "本机 .docx / .pdf / .txt / .md / .json 文件路径"},
                        "rows": {
                            "type": "array",
                            "description": "已整理好的标准知识库条目数组（title/keywords/answer 等）",
                            "items": {"type": "object"},
                        },
                        "use_llm": {
                            "type": "boolean",
                            "default": True,
                            "description": "配置云端模型时是否使用大模型智能整理，默认 true",
                        },
                    },
                },
                "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
            },
            {
                "name": "get_contact_memory",
                "description": "查询指定私聊联系人在知回中的长期结构化偏好（称呼/偏好/备注）和最近对话轮次。",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "chat": {"type": "string", "description": "私聊联系人备注名"},
                        "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 10},
                    },
                    "required": ["chat"],
                },
                "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
            },
            {
                "name": "clear_contact_memory",
                "description": "清除指定联系人在知回本地 SQLite 中的全部长期偏好与历史对话轮次。",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "chat": {"type": "string", "description": "私聊联系人备注名"},
                    },
                    "required": ["chat"],
                },
                "annotations": {"readOnlyHint": False, "destructiveHint": True, "openWorldHint": False},
            },
            {
                "name": "get_runtime_status",
                "description": "获取知回 MCP 服务的当前模型配置、知识库条目数、白名单人数及 macOS 录屏/控制权限状态。",
                "inputSchema": {"type": "object", "properties": {}},
                "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
            },
        ]

    @staticmethod
    def resource_definitions() -> list[dict]:
        return [
            {
                "uri": "zhihui://status",
                "name": "运行状态与权限摘要",
                "description": "知回模型配置、知识库、白名单统计与 macOS 权限状态",
                "mimeType": "application/json",
            },
            {
                "uri": "zhihui://whitelist",
                "name": "实时白名单与待放行列表",
                "description": "当前生效的私聊白名单联系人及待放行陌生私聊候选",
                "mimeType": "application/json",
            },
            {
                "uri": "zhihui://knowledge",
                "name": "当前生效知识库",
                "description": "全部标准知识库条目 JSON",
                "mimeType": "application/json",
            },
        ]

    @staticmethod
    def resource_templates() -> list[dict]:
        return [
            {
                "uriTemplate": "zhihui://contacts/{chat}/memory",
                "name": "联系人长期偏好与近期对话",
                "description": "读取指定私聊联系人在本地 SQLite 中隔离保存的长期记忆与历史轮次",
                "mimeType": "application/json",
            }
        ]

    # ------------------------------------------------------------------
    # Tool Implementations
    # ------------------------------------------------------------------

    def _tool_generate_reply(self, args: dict) -> dict:
        chat = str(args.get("chat") or "").strip()
        text = str(args.get("text") or "")
        kind = str(args.get("kind") or "text").strip()
        save_memory = bool(args.get("save_memory", False))
        if not chat:
            raise ValueError("缺少必填参数 chat")
        if kind not in ("text", "voice", "file", "image"):
            raise ValueError("kind 必须为 text / voice / file / image")

        with self._lock:
            self._sync_state_locked()
            canon = canonical_contact(chat, self.agent.cfg.contacts)
            if save_memory:
                decision = self.agent.handle(Event(uuid4().hex, canon, text, kind), demo=True)
            else:
                # Clone this contact's facts & turns into an isolated in-memory store so preview never mutates SQLite
                scratch = Memory(":memory:")
                try:
                    facts, turns = self.memory.context(canon, self.agent.cfg.history)
                    for idx, (q, a) in enumerate(turns):
                        scratch.record(canon, f"snap-{idx}", q, a, "confirmed" if a else "draft", facts)
                    if facts and not turns:
                        scratch.db.execute(
                            "INSERT OR REPLACE INTO contacts VALUES(?,?)",
                            (canon, json.dumps(facts, ensure_ascii=False)),
                        )
                        scratch.db.commit()
                    preview_agent = Agent(self.agent.cfg, scratch, self.agent.generate)
                    preview_agent.rows = list(self.agent.rows)
                    decision = preview_agent.handle(Event(uuid4().hex, canon, text, kind), demo=True)
                finally:
                    scratch.db.close()

        return {**asdict(decision), "chat": canon, "saved_memory": save_memory}

    def _tool_read_active_wechat_chat(self, args: dict) -> dict:
        limit = int(args.get("limit", 20))
        if not 1 <= limit <= 60:
            raise ValueError("limit 应在 1 到 60 之间")

        if self.mirror_url:
            import httpx

            resp = httpx.get(f"{self.mirror_url}/mirror/state", timeout=5.0)
            resp.raise_for_status()
            snap = resp.json()
            active = snap.get("active", "")
            items = snap.get("items") or []
            active_item = next((it for it in items if it.get("name") == active), items[0] if items else None)
            msgs = (active_item.get("messages") or [])[-limit:] if active_item else []
            return {
                "ok": True,
                "source": "mirror",
                "active_chat": active,
                "is_group": bool(active_item.get("group")) if active_item else False,
                "whitelisted": matches_whitelist(active, snap.get("contacts") or []),
                "messages": msgs,
                "sidebar": [
                    {"name": it.get("name"), "group": it.get("group"), "unread": it.get("unread", 0), "preview": it.get("preview", "")}
                    for it in items[:20]
                ],
            }

        screen_ok, _, _ = self._permissions()
        if self._reader_factory is None:
            if not screen_ok:
                return {
                    "ok": False,
                    "reason": "未授予屏幕录制权限（macOS 27+ 名称为「录屏与系统录音」），无法只读抓取真机微信窗口。",
                }
            if not os.getenv("DASHSCOPE_API_KEY"):
                return {"ok": False, "reason": "未配置 DASHSCOPE_API_KEY，无法调用视觉模型识别微信窗口。"}

        from wechat_reader.capture_lease import CaptureBusy, CaptureLease

        base = ROOT / "data" / "agent"
        base.mkdir(parents=True, exist_ok=True, mode=0o700)
        with tempfile.TemporaryDirectory(dir=base) as scratch:
            prev_temp = tempfile.tempdir
            tempfile.tempdir = scratch
            try:
                if self._reader_factory is not None:
                    reader = self._reader_factory()
                else:
                    from .desktop import build_adaptive_reader

                    reader = build_adaptive_reader(self.base_cfg)
                if hasattr(reader, "always_use_api"):
                    reader.always_use_api = True
                with CaptureLease():
                    frame = reader.perceive()
            except CaptureBusy:
                return {"ok": False, "reason": "真机微信正由其他采集任务占用，请稍后重试。"}
            finally:
                tempfile.tempdir = prev_temp

        if frame is None:
            return {"ok": False, "reason": "未检测到可见的真机微信窗口。"}

        with self._lock:
            self._sync_state_locked()
            contacts = self.agent.cfg.contacts
        canon = canonical_contact(frame.chat_name or "", contacts)
        in_wl = matches_whitelist(canon, contacts)
        if canon and not frame.is_group and not in_wl:
            preview = frame.messages[-1].text if frame.messages else ""
            self.whitelist.note_candidate(canon, preview)
        return {
            "ok": True,
            "source": "capture",
            "active_chat": canon,
            "is_group": bool(frame.is_group),
            "whitelisted": in_wl,
            "messages": [
                {
                    "self": m.sender_type.value == "self",
                    "sender": m.sender,
                    "kind": m.message_type,
                    "text": m.text,
                }
                for m in frame.messages[-limit:]
            ],
            "sidebar": [
                {
                    "name": canonical_contact(row.nickname, contacts),
                    "unread": row.unread_count,
                    "preview": row.last_message_preview,
                    "timestamp": row.timestamp,
                }
                for row in frame.chat_list_items[:20]
            ],
        }

    def _tool_send_wechat_reply(self, args: dict) -> dict:
        chat = str(args.get("chat") or "").strip()
        text = str(args.get("text") or "").strip()
        dry_run = bool(args.get("dry_run", True))
        if not chat:
            raise ValueError("缺少必填参数 chat")
        if not text or len(text) > 600 or "\x00" in text:
            raise ValueError("发送文本必须为 1 到 600 字的合法纯文本")

        valid_private_contact(chat)
        with self._lock:
            self._sync_state_locked()
            contacts = self.agent.cfg.contacts
            if not matches_whitelist(chat, contacts):
                return {"status": "blocked", "chat": chat, "reason": "目标联系人不在白名单内，拒绝发送"}
            canon = canonical_contact(chat, contacts)
            # Reuse safety rejection checks against spam/secrets on outgoing text too
            reject_reason = self.agent.reject(Event("", canon, text, "text"))
            if reject_reason:
                return {"status": "blocked", "chat": canon, "reason": f"触发安全拦截：{reject_reason}"}

        if dry_run:
            return {
                "status": "dry_run",
                "allowed": True,
                "chat": canon,
                "text": text,
                "allow_send_enabled": self.allow_send,
                "reason": "试运行校验通过，未发往真机微信；如需真实发送请传 dry_run=false 且启动 MCP 时开启 --allow-send。",
            }

        if not self.allow_send:
            return {
                "status": "blocked",
                "chat": canon,
                "reason": "MCP 服务未开启真机发送权限。请在启动参数加上 --allow-send 或设置 AGENT_ALLOW_SEND=1。",
            }

        _, control_ok, _ = self._permissions()
        if not control_ok:
            return {
                "status": "blocked",
                "chat": canon,
                "reason": "未授予 macOS 控制权限（macOS 27+：隐私与安全性 → 系统与App保护覆盖；macOS 14–26：辅助功能）。",
            }

        if self._sender_factory is not None:
            sender = self._sender_factory()
        else:
            from .desktop import DesktopControls
            from .sender import PrivateSender

            sender = PrivateSender(automation=DesktopControls())

        result = sender.send(text, chat_name=canon)
        status = "pending" if (result.success or result.unconfirmed) else "failed"
        return {
            "status": status,
            "chat": canon,
            "text": text,
            "error": result.error or "",
        }

    def _tool_list_whitelist(self, _args: dict) -> dict:
        return self.whitelist.snapshot()

    def _tool_update_whitelist(self, args: dict) -> dict:
        action = str(args.get("action") or "").strip().lower()
        name = str(args.get("name") or "").strip()
        if action not in ("add", "remove"):
            raise ValueError("action 必须为 add 或 remove")
        if not name:
            raise ValueError("缺少必填参数 name")
        if action == "add":
            res = self.whitelist.add(name)
            changed = bool(res["added"])
        else:
            res = self.whitelist.remove(name)
            changed = bool(res["removed"])
        with self._lock:
            self._sync_state_locked()
        snap = self.whitelist.snapshot()
        return {"ok": True, "action": action, "name": res["name"], "changed": changed, **snap}

    def _tool_search_knowledge(self, args: dict) -> dict:
        query = str(args.get("query") or "").strip()
        top_k = int(args.get("top_k", 5))
        if not query:
            raise ValueError("缺少必填参数 query")
        if not 1 <= top_k <= 10:
            raise ValueError("top_k 应在 1 到 10 之间")

        with self._lock:
            self._sync_state_locked()
            rows = list(self.agent.rows)

        plan = local_plan(rows, query, [])
        by_title = {r["title"]: r for r in rows}
        hits = [by_title[t] for t in plan.titles if t in by_title]
        seen = {r["title"] for r in hits}
        q_norm = compact(query)
        if len(hits) < top_k and q_norm:
            scored = []
            for row in rows:
                if row["title"] in seen:
                    continue
                hay = compact(" ".join([row["title"], row.get("question", ""), *row.get("keywords", []), row["answer"]]))
                score = sum(1 for tok in (row["title"], *row.get("keywords", [])) if compact(tok) and compact(tok) in q_norm)
                if q_norm in hay:
                    score += 5
                if score > 0:
                    scored.append((score, row))
            scored.sort(key=lambda item: item[0], reverse=True)
            for _, row in scored[: top_k - len(hits)]:
                hits.append(row)
        return {"query": query, "total_rows": len(rows), "matches": hits[:top_k]}

    def _tool_import_knowledge(self, args: dict) -> dict:
        mode = str(args.get("mode") or "append").strip().lower()
        if mode not in ("append", "replace"):
            raise ValueError("mode 必须为 append 或 replace")
        raw_text = str(args.get("raw_text") or "")
        file_path = str(args.get("file_path") or "").strip()
        direct_rows = args.get("rows")
        use_llm = bool(args.get("use_llm", True))

        with self._lock:
            self._sync_state_locked()
            current_rows = list(self.agent.rows)
        existing_titles = {r["title"] for r in current_rows}

        engine = "direct"
        calls = 0
        tokens = 0
        if isinstance(direct_rows, list) and direct_rows:
            parsed = direct_rows
        else:
            extracted_direct = None
            text = raw_text
            if file_path:
                src = Path(file_path).expanduser()
                if not src.is_file():
                    raise ValueError(f"找不到文件：{src}")
                if src.stat().st_size > MAX_UPLOAD_BYTES:
                    raise ValueError("文件超过 5 MB 大小限制")
                text, extracted_direct = extract_file(
                    src.name, src.read_bytes(), preserve_structure=use_llm and isinstance(self.model, LanguageModel)
                )
            elif not text.strip():
                raise ValueError("请提供 raw_text、file_path 或 rows 至少一项")

            if extracted_direct is not None:
                parsed = extracted_direct
                engine = "json"
            elif use_llm and isinstance(self.model, LanguageModel):
                parsed, calls, tokens = structure_with_llm_with_usage(text, self.model, existing_titles=existing_titles)
                engine = self.model.cfg.model
            else:
                parsed = structure_offline(text, existing_titles=existing_titles)
                engine = "offline"

        with self._lock:
            self._sync_state_locked()
            merged, stats = merge_rows(list(self.agent.rows), parsed, mode=mode)
            _atomic_write_json(self.knowledge_write_path, merged)
            self.agent.rows = merged
            self._kb_mtime_ns = self.knowledge_write_path.stat().st_mtime_ns

        if isinstance(self.model, LanguageModel):
            self.model.index_knowledge(merged)

        return {
            "ok": True,
            "mode": mode,
            **stats,
            "engine": engine,
            "calls": calls,
            "tokens": tokens,
            "saved_to": str(self.knowledge_write_path),
            "titles": [r["title"] for r in parsed],
        }

    def _tool_get_contact_memory(self, args: dict) -> dict:
        chat = str(args.get("chat") or "").strip()
        limit = int(args.get("limit", 10))
        if not chat:
            raise ValueError("缺少必填参数 chat")
        if not 1 <= limit <= 50:
            raise ValueError("limit 应在 1 到 50 之间")
        with self._lock:
            self._sync_state_locked()
            canon = canonical_contact(chat, self.agent.cfg.contacts)
            facts, turns = self.memory.context(canon, limit)
        return {
            "chat": canon,
            "facts": facts,
            "turns": [{"question": q, "answer": a, "confirmed": bool(a)} for q, a in turns],
        }

    def _tool_clear_contact_memory(self, args: dict) -> dict:
        chat = str(args.get("chat") or "").strip()
        if not chat:
            raise ValueError("缺少必填参数 chat")
        with self._lock:
            self._sync_state_locked()
            canon = canonical_contact(chat, self.agent.cfg.contacts)
            self.memory.clear(canon)
            if canon != chat:
                self.memory.clear(chat)
        return {"ok": True, "chat": canon}

    def _tool_get_runtime_status(self, _args: dict) -> dict:
        screen_ok, control_ok, wechat_ver = self._permissions()
        with self._lock:
            self._sync_state_locked()
            kb_count = len(self.agent.rows)
            wl_count = len(self.agent.cfg.contacts)
        active_kb = self.knowledge_write_path if self.knowledge_write_path.exists() else self.knowledge_read_path
        return {
            "server": SERVER_NAME,
            "version": SERVER_VERSION,
            "protocol_versions": list(SUPPORTED_PROTOCOLS),
            "provider": self.cfg.provider if self.model else "offline",
            "model": self.model.cfg.model if self.model else "offline",
            "cloud": bool(self.model),
            "allow_send": self.allow_send,
            "knowledge_path": str(active_kb),
            "knowledge_count": kb_count,
            "whitelist_count": wl_count,
            "db_path": str(self.db_path),
            "macos_version": platform.mac_ver()[0] or platform.system(),
            "wechat_version": wechat_ver,
            "screen_permission": screen_ok,
            "control_permission": control_ok,
        }

    def call_tool(self, name: str, arguments: dict | None = None) -> tuple[dict, bool]:
        handlers = {
            "generate_reply": self._tool_generate_reply,
            "read_active_wechat_chat": self._tool_read_active_wechat_chat,
            "send_wechat_reply": self._tool_send_wechat_reply,
            "list_whitelist": self._tool_list_whitelist,
            "update_whitelist": self._tool_update_whitelist,
            "search_knowledge": self._tool_search_knowledge,
            "import_knowledge": self._tool_import_knowledge,
            "get_contact_memory": self._tool_get_contact_memory,
            "clear_contact_memory": self._tool_clear_contact_memory,
            "get_runtime_status": self._tool_get_runtime_status,
        }
        handler = handlers.get(name)
        if handler is None:
            raise KeyError(f"未知工具：{name}")
        try:
            result = handler(arguments or {})
            return result, False
        except (ValueError, ModelError, OSError) as exc:
            return {"error": str(exc)}, True

    def read_resource(self, uri: str) -> dict:
        if uri == "zhihui://status":
            data = self._tool_get_runtime_status({})
        elif uri == "zhihui://whitelist":
            data = self._tool_list_whitelist({})
        elif uri == "zhihui://knowledge":
            with self._lock:
                self._sync_state_locked()
                data = {"total": len(self.agent.rows), "rows": list(self.agent.rows)}
        elif uri.startswith("zhihui://contacts/") and uri.endswith("/memory"):
            raw_chat = uri[len("zhihui://contacts/") : -len("/memory")]
            chat = unquote(raw_chat).strip()
            if not chat:
                raise KeyError(f"无效联系人 URI：{uri}")
            data = self._tool_get_contact_memory({"chat": chat, "limit": 20})
        else:
            raise KeyError(f"未知资源 URI：{uri}")
        return {
            "contents": [
                {
                    "uri": uri,
                    "mimeType": "application/json",
                    "text": json.dumps(data, ensure_ascii=False, indent=2),
                }
            ]
        }

    # ------------------------------------------------------------------
    # JSON-RPC 2.0 Dispatcher (shared by stdio and Streamable HTTP)
    # ------------------------------------------------------------------

    @staticmethod
    def _error(req_id: Any, code: int, message: str) -> dict:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}

    def handle_message(self, message: Any) -> dict | None:
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
            req_id = message.get("id") if isinstance(message, dict) else None
            return self._error(req_id, -32600, "Invalid Request")

        method = message["method"]
        params = message.get("params") or {}
        has_id = "id" in message
        req_id = message.get("id")

        # Notifications require no response per JSON-RPC 2.0 & MCP spec
        if not has_id or method.startswith("notifications/"):
            return None

        if not isinstance(params, dict):
            return self._error(req_id, -32602, "Invalid params")

        if method == "initialize":
            requested = str(params.get("protocolVersion") or "")
            negotiated = requested if requested in SUPPORTED_PROTOCOLS else DEFAULT_PROTOCOL
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": negotiated,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"subscribe": False, "listChanged": False},
                    },
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                    "instructions": SERVER_INSTRUCTIONS,
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": self.tool_definitions()}}

        if method == "tools/call":
            tool_name = params.get("name")
            arguments = params.get("arguments")
            if not isinstance(tool_name, str) or (arguments is not None and not isinstance(arguments, dict)):
                return self._error(req_id, -32602, "Invalid params: expected name (string) and optional arguments (object)")
            try:
                payload, is_error = self.call_tool(tool_name, arguments)
            except KeyError as exc:
                return self._error(req_id, -32602, str(exc))
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}],
                    "structuredContent": payload,
                    "isError": is_error,
                },
            }

        if method == "resources/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"resources": self.resource_definitions()}}

        if method == "resources/templates/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"resourceTemplates": self.resource_templates()}}

        if method == "resources/read":
            uri = params.get("uri")
            if not isinstance(uri, str) or not uri:
                return self._error(req_id, -32602, "Invalid params: uri is required")
            try:
                result = self.read_resource(uri)
            except KeyError as exc:
                return self._error(req_id, -32602, str(exc))
            return {"jsonrpc": "2.0", "id": req_id, "result": result}

        return self._error(req_id, -32601, f"Method not found: {method}")

    def serve_stdio(self, stdin=None, stdout=None) -> None:
        """Serve newline-delimited MCP JSON-RPC 2.0 over stdin/stdout (stdout kept strictly JSON-only)."""
        logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
        in_stream = stdin or sys.stdin
        out_stream = stdout or sys.stdout
        for raw_line in in_stream:
            line = raw_line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                resp = self._error(None, -32700, "Parse error")
            else:
                if isinstance(msg, list):
                    responses = [r for item in msg if (r := self.handle_message(item)) is not None]
                    resp = responses if responses else None
                else:
                    resp = self.handle_message(msg)
            if resp is not None:
                out_stream.write(json.dumps(resp, ensure_ascii=False) + "\n")
                out_stream.flush()


def mcp_http_app(server: ZhihuiMCPServer, *, token: str = ""):
    """Create a loopback-only FastAPI Streamable HTTP MCP endpoint (/mcp + /health)."""
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
    expected_token = (token or "").strip()

    @app.get("/health")
    def health():
        return {"ok": True, "server": SERVER_NAME, "version": SERVER_VERSION}

    @app.post("/mcp")
    async def mcp_endpoint(request: Request):
        if expected_token:
            auth = request.headers.get("authorization", "")
            prefix = "Bearer "
            provided = auth[len(prefix) :] if auth.startswith(prefix) else ""
            if not provided or not hmac.compare_digest(provided, expected_token):
                return JSONResponse({"detail": "Unauthorized"}, status_code=401)
        try:
            body = await request.json()
        except Exception:
            return JSONResponse(server._error(None, -32700, "Parse error"), status_code=400)

        if isinstance(body, list):
            if not body:
                return JSONResponse(server._error(None, -32600, "Invalid Request"), status_code=400)
            responses = [r for item in body if (r := server.handle_message(item)) is not None]
            if not responses:
                return Response(status_code=202)
            return JSONResponse(responses)

        response = server.handle_message(body)
        if response is None:
            return Response(status_code=202)
        return JSONResponse(response)

    return app
