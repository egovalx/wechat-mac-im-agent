"""Isolated WeChat test surface. All I/O terminates in the requesting browser tab."""

import asyncio
import base64
import binascii
import re
from dataclasses import asdict, replace
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from src.action.chat_list_clicker import ChatListClicker
from src.action.system_automation import SystemAutomation
from src.models.base import ChatListItem, ChatMessage, PerceptionResult, Rect, SenderType

from .engine import Agent, LanguageModel, ModelError, offline
from .ingest import (
    MAX_UPLOAD_BYTES,
    extract_file,
    merge_rows,
    structure_offline,
    structure_with_llm_with_usage,
)
from .knowledge import knowledge as load_knowledge
from .knowledge import validate_rows
from .memory import Memory
from .monitor import Monitor
from .sender import PrivateSender
from .settings import Settings
from .whitelist import valid_private_contact

ASSETS = Path(__file__).with_name("sim")


class ParseRequest(BaseModel):
    text: str = Field(default="", max_length=65_000)
    filename: str = Field(default="", max_length=256)
    content_b64: str = Field(default="", max_length=7_200_000)
    use_llm: bool = True


class ApplyRequest(BaseModel):
    rows: list[dict]
    mode: str = "append"


class ContactRequest(BaseModel):
    name: str = Field(min_length=1, max_length=64)


class PauseRequest(BaseModel):
    paused: bool


class SendModeRequest(BaseModel):
    enabled: bool
    allow_switch: bool | None = None


class TabControls(SystemAutomation):
    """Interpret only the sender's three editing operations. Never execute scripts or use the OS clipboard."""

    def __init__(self, request):
        self.request = request
        self.clip = ""

    def get_window_rect(self, app_name):
        return True, Rect(*self.request("bounds")), ""

    def get_frontmost_app(self, app_name):
        return True, "simulation"

    def activate_app(self, app_name):
        return False

    def click_at(self, x, y):
        return self.request("click", x=x, y=y) is True

    def set_clipboard_text(self, text):
        self.clip = text
        return True

    def get_clipboard_text(self):
        return True, self.clip

    def run_applescript(self, script, timeout=5):
        if (
            'keystroke "v" using command down' in script
            or "key code 9 using command down" in script
            or 'menu item "粘贴"' in script
            or '"粘贴"' in script
        ):
            done = self.request("paste", text=self.clip)
        elif (
            'keystroke "c" using command down' in script
            or "key code 8 using command down" in script
            or 'menu item "拷贝"' in script
            or '"复制"' in script
        ):
            selection = self.request("copy")
            done = isinstance(selection, str)
            if done:
                self.clip = selection
        elif "keystroke return" in script:
            done = self.request("return")
        else:
            raise RuntimeError("模拟器不支持该操作")
        return (0, "", "") if done else (1, "", "模拟输入框未就绪")

    def capture_screen(self, *args, **kwargs):
        raise RuntimeError("模拟器禁止桌面截图")

    def send_keys(self, *args, **kwargs):
        raise RuntimeError("模拟器禁止系统按键")


class TabSender(PrivateSender):
    def __init__(self, controls):
        if not isinstance(controls, TabControls):
            raise TypeError("只允许模拟操作")
        super().__init__(automation=controls)

    def _read_chat_title(self):
        return self.automation.request("title")


def visible_frame(data):
    """Read only rendered rows and bubbles. A browser cannot set a screenshot path or choose a desktop target."""
    name = data["name"]
    scale = data["scale"]
    if not 0.5 <= scale <= 5 or not name:
        raise ValueError("无效模拟窗口")
    messages = [
        ChatMessage(
            text=m["text"],
            sender="自己" if m["self"] else name,
            sender_type=SenderType.SELF if m["self"] else SenderType.OTHER,
            chat_name=name,
            message_type=m["kind"],
        )
        for m in data["messages"][-60:]
    ]
    rows = [ChatListItem(r["name"], "", str(r["unread"]), "", Rect(*r["rect"])) for r in data["rows"][:40]]
    return PerceptionResult(
        name,
        messages,
        rows,
        "",
        is_group=data["group"],
        window_rect=Rect(*data["bounds"]),
        scale_factor=scale,
        debug_info={"simulated": True},
    )


class TabSession:
    def __init__(self, request, model=None, *, rows=None, contacts=None, on_candidate=None):
        self.request = request
        self.memory = Memory(":memory:")
        self.model = model
        self._last_frame = None
        self.on_candidate = on_candidate
        # Never inherit desktop contacts, private knowledge paths or permission settings.
        cfg = replace(Settings.load(demo=True, isolated=True), allow_send=True)
        if contacts is not None:
            cfg = replace(cfg, contacts=frozenset(contacts))
        self.controls = TabControls(request)
        agent = Agent(cfg, self.memory, model or offline, tool_executor=self.execute_tool)
        if rows is not None:
            agent.rows = [dict(r) for r in rows]
        self.monitor = Monitor(
            agent,
            sender=TabSender(self.controls),
            refresh=lambda: self.read("recheck"),
            switch=self.switch,
        )

    def execute_tool(self, name, event):
        """Execute safe local tools for natural-language requests entered in the simulator chat."""
        agent = self.monitor.agent
        if name == "get_runtime_status":
            provider = self.model.cfg.provider if self.model else "offline"
            model = self.model.cfg.model if self.model else "规则回复"
            return (
                "运行状态",
                f"当前模拟服务运行正常，模型为 {model}（{provider}），知识库有 {len(agent.rows)} 条，"
                f"白名单有 {len(agent.cfg.contacts)} 位联系人。模拟器不读取真实微信，也不需要 macOS 微信权限。",
            )
        if name == "list_whitelist":
            contacts = "、".join(sorted(agent.cfg.contacts)) or "暂无联系人"
            return "白名单查询", f"当前自动回复白名单包括：{contacts}。"
        if name == "get_contact_memory":
            facts, turns = self.memory.context(event.chat, agent.cfg.history)
            fact_text = "、".join(f"{key}是{value}" for key, value in facts.items()) or "暂无长期偏好"
            turn_text = "；".join(f"问过‘{question}’" for question, _ in turns[-3:] if question)
            suffix = f" 最近对话：{turn_text}。" if turn_text else "。"
            return "联系人记忆", f"{event.chat}的记忆是：{fact_text}{suffix}"
        if name == "read_active_wechat_chat":
            frame = self._last_frame
            if frame is None:
                return "当前会话", "当前还没有可读取的模拟聊天画面。"
            messages = "；".join(f"{message.sender}：{message.text}" for message in frame.messages[-5:]) or "暂无消息"
            return "当前会话", f"当前模拟会话是{frame.chat_name}，最近消息：{messages}。"
        if name == "send_wechat_reply":
            match = re.search(r"[“\"]([^”\"]+)[”\"]", event.text)
            text = match.group(1).strip() if match else event.text.strip()
            if event.chat not in agent.cfg.contacts:
                return "发送拦截", f"{event.chat}不在白名单内，已拒绝模拟发送。"
            return "模拟发送", f"已模拟发送给{event.chat}：{text}。这条消息只显示在模拟微信，不会发往真实微信。"
        return "工具处理", "当前模拟器暂不支持这个系统操作。"

    def set_rows(self, rows):
        self.monitor.agent.rows = [dict(r) for r in rows]

    def set_contacts(self, contacts):
        self.monitor.agent.cfg = replace(self.monitor.agent.cfg, contacts=frozenset(contacts))

    def switch(self, frame, row):
        return ChatListClicker(frame.window_rect, frame.scale_factor, automation=self.controls).click_item(row)

    def read(self, action="read"):
        return visible_frame(self.request(action))

    def tick(self):
        frame = self.read()
        self._last_frame = frame
        if self.on_candidate and frame:
            allowed = self.monitor.agent.cfg.contacts
            if frame.chat_name and not frame.is_group and frame.chat_name not in allowed:
                self.on_candidate(frame.chat_name, frame.messages[-1].text if frame.messages else "")
            for row in frame.chat_list_items:
                if row.nickname and row.nickname not in allowed and str(row.unread_count).isdecimal() and int(row.unread_count) > 0:
                    self.on_candidate(row.nickname, f"{row.unread_count} 条未读")
        decision = self.monitor.step(frame)
        return {**asdict(decision), "chat": frame.chat_name, "bubbles": len(frame.messages)}

    def close(self):
        self.memory.db.close()


def simulator_app(*, llm=False, mirror=None):
    # Only the local process owner can opt in. The page cannot enable cloud access on its own.
    model = (mirror.model if mirror is not None else (LanguageModel(Settings.load(demo=True)) if llm else None))
    default_cfg = Settings.load(demo=True, isolated=True)
    default_rows = load_knowledge(default_cfg.knowledge)
    default_contacts = sorted(default_cfg.contacts)
    active_rows: list[dict] = [dict(r) for r in (mirror.agent.rows if mirror is not None else default_rows)]
    active_contacts: list[str] = list(default_contacts)
    recent_candidates: list[dict] = []
    live_sessions: set[TabSession] = set()

    def broadcast_rows():
        snapshot = [dict(r) for r in active_rows]
        if mirror is not None:
            mirror.set_rows(snapshot)
        for tab in list(live_sessions):
            tab.set_rows(snapshot)

    def broadcast_contacts():
        snapshot = list(active_contacts)
        for tab in list(live_sessions):
            tab.set_contacts(snapshot)

    def record_candidate(name: str, preview: str = ""):
        try:
            clean = valid_private_contact(name)
        except ValueError:
            return
        if clean in active_contacts:
            return
        recent_candidates[:] = [c for c in recent_candidates if c["name"] != clean]
        recent_candidates.insert(0, {"name": clean, "preview": (preview or "")[:50]})
        del recent_candidates[15:]

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    @app.middleware("http")
    async def protect(request: Request, call_next):
        if request.method not in ("GET", "HEAD", "OPTIONS") and (
            request.headers.get("x-sim-control") != "1"
            or request.headers.get("origin") != "http://" + request.headers.get("host", "")
        ):
            return JSONResponse({"detail": "请从本机抓取控制台操作"}, status_code=403)
        res = await call_next(request)
        res.headers["Content-Security-Policy"] = (
            "default-src 'self'; connect-src 'self' ws://127.0.0.1:* ws://localhost:*; "
            "frame-ancestors 'none'; base-uri 'none'; object-src 'none'; form-action 'none'"
        )
        res.headers["Cache-Control"] = "no-store"
        return res

    @app.get("/")
    def page():
        return FileResponse(ASSETS / "index.html")

    @app.get("/control")
    def control():
        return FileResponse(ASSETS / "control.html")

    @app.get("/mode")
    def mode():
        return {
            "model": model.cfg.model if model else "offline",
            "cloud": bool(model),
            "mirror": mirror is not None,
        }

    @app.get("/knowledge")
    def kb_rows():
        return [dict(r) for r in active_rows]

    @app.post("/knowledge/parse")
    async def kb_parse(req: ParseRequest):
        source = "粘贴文本"
        direct_rows = None
        text = req.text
        if req.content_b64:
            if len(req.content_b64) > int(MAX_UPLOAD_BYTES * 1.4):
                raise HTTPException(400, "上传文件超过 5 MB 大小限制")
            try:
                raw = base64.b64decode(req.content_b64, validate=True)
            except (binascii.Error, ValueError):
                raise HTTPException(400, "文件内容编码无效") from None
            source = Path(req.filename or "upload.txt").name
            try:
                text, direct_rows = extract_file(source, raw)
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from None
        elif not text.strip():
            raise HTTPException(400, "请先粘贴文字或上传 .docx / .txt / .md / .json 文件")

        if direct_rows is not None:
            return {"rows": direct_rows, "source": source, "raw_chars": len(text), "engine": "json", "calls": 0, "tokens": 0}

        existing = {r["title"] for r in active_rows}
        use_cloud = bool(model and req.use_llm)
        try:
            if use_cloud:
                rows, calls, tokens = await asyncio.to_thread(
                    structure_with_llm_with_usage, text, model, existing_titles=existing
                )
                return {
                    "rows": rows,
                    "source": source,
                    "raw_chars": len(text),
                    "engine": model.cfg.model,
                    "calls": calls,
                    "tokens": tokens,
                }
            rows = structure_offline(text, existing_titles=existing)
            return {"rows": rows, "source": source, "raw_chars": len(text), "engine": "offline", "calls": 0, "tokens": 0}
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        except ModelError as exc:
            raise HTTPException(502, str(exc)) from None

    @app.post("/knowledge/apply")
    def kb_apply(req: ApplyRequest):
        nonlocal active_rows
        try:
            merged, stats = merge_rows(active_rows, req.rows, mode=req.mode)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        active_rows = merged
        broadcast_rows()
        return {"ok": True, **stats, "rows": [dict(r) for r in active_rows]}

    @app.post("/knowledge/reset")
    def kb_reset():
        nonlocal active_rows
        active_rows = [dict(r) for r in default_rows]
        broadcast_rows()
        return {"ok": True, "total": len(active_rows), "rows": [dict(r) for r in active_rows]}

    @app.get("/contacts")
    def get_contacts():
        if mirror is not None:
            return mirror.whitelist.snapshot()
        return {"contacts": list(active_contacts), "candidates": list(recent_candidates)}

    @app.post("/contacts/add")
    async def add_contact(req: ContactRequest):
        if mirror is not None:
            try:
                res = mirror.whitelist.add(req.name)
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from None
            # In read-only mirror mode, immediately generate a simulated reply to the newly approved
            # contact's latest unanswered incoming message so the user sees results right away.
            await asyncio.to_thread(mirror.reply_current_tail, res["name"])
            snap = mirror.whitelist.snapshot()
            return {"ok": True, "added": res["added"], "name": res["name"], **snap}
        try:
            clean = valid_private_contact(req.name)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        added = clean not in active_contacts
        if added:
            active_contacts.append(clean)
        recent_candidates[:] = [c for c in recent_candidates if c["name"] != clean]
        broadcast_contacts()
        return {"ok": True, "added": added, "name": clean, "contacts": list(active_contacts), "candidates": list(recent_candidates)}

    @app.post("/contacts/remove")
    def remove_contact(req: ContactRequest):
        if mirror is not None:
            res = mirror.whitelist.remove(req.name)
            snap = mirror.whitelist.snapshot()
            return {"ok": True, "removed": res["removed"], "name": res["name"], **snap}
        clean = req.name.strip()
        removed = clean in active_contacts
        if removed:
            active_contacts.remove(clean)
        broadcast_contacts()
        return {"ok": True, "removed": removed, "name": clean, "contacts": list(active_contacts), "candidates": list(recent_candidates)}

    @app.post("/contacts/reset")
    def reset_contacts():
        if mirror is not None:
            mirror.whitelist.clear_candidates()
            return {"ok": True, **mirror.whitelist.snapshot()}
        active_contacts[:] = list(default_contacts)
        recent_candidates.clear()
        broadcast_contacts()
        return {"ok": True, "contacts": list(active_contacts), "candidates": []}

    @app.get("/mirror/state")
    def mirror_state():
        if mirror is None:
            raise HTTPException(404, "当前未开启真机镜像模式")
        return mirror.state_snapshot()

    @app.post("/mirror/pause")
    def mirror_pause(req: PauseRequest):
        if mirror is None:
            raise HTTPException(404, "当前未开启真机镜像模式")
        mirror.set_paused(req.paused)
        return mirror.state_snapshot()

    @app.post("/mirror/clear")
    def mirror_clear():
        if mirror is None:
            raise HTTPException(404, "当前未开启真机镜像模式")
        mirror.clear_mirror()
        return mirror.state_snapshot()

    @app.post("/mirror/open-permission")
    def mirror_open_permission():
        if mirror is None:
            raise HTTPException(404, "当前未开启真机镜像模式")
        mirror.open_screen_permission()
        return {"ok": True}

    @app.post("/mirror/send-mode")
    def mirror_send_mode(req: SendModeRequest):
        if mirror is None:
            raise HTTPException(404, "当前未开启真机镜像模式")
        res = mirror.set_live_send(req.enabled, allow_switch=req.allow_switch)
        return {**mirror.state_snapshot(), **res}

    @app.post("/mirror/open-accessibility")
    def mirror_open_accessibility():
        if mirror is None:
            raise HTTPException(404, "当前未开启真机镜像模式")
        mirror.open_accessibility_permission()
        return {"ok": True}

    pairs: dict[tuple[str, str], WebSocket] = {}

    @app.websocket("/pair/{role}/{room}")
    async def pair(ws: WebSocket, role: str, room: str):
        """Connect two independent windows even when they run in separate browser processes."""
        if (
            ws.headers.get("origin") != "http://" + ws.headers.get("host", "")
            or role not in {"client", "control"}
            or not room.isalnum()
            or len(room) > 64
        ):
            await ws.close(code=1008)
            return
        key = (room, role)
        other = (room, "control" if role == "client" else "client")
        await ws.accept()
        if key in pairs:
            await ws.close(code=4001, reason="Room already in use")
            return
        pairs[key] = ws
        try:
            if other in pairs:
                await pairs[other].send_json({"pair": True})
                await ws.send_json({"pair": True})
            while True:
                msg = await ws.receive_json()
                if not isinstance(msg, dict) or "pair" in msg:
                    await ws.close(code=1008)
                    break
                if other in pairs:
                    await pairs[other].send_json(msg)
        except WebSocketDisconnect:
            pass
        finally:
            pairs.pop(key, None)
            if other in pairs:
                try:
                    await pairs[other].send_json({"pair": False})
                except (WebSocketDisconnect, RuntimeError):
                    pass

    @app.websocket("/session")
    async def session(ws: WebSocket):
        if ws.headers.get("origin") != "http://" + ws.headers.get("host", ""):
            await ws.close(code=1008)
            return
        await ws.accept()
        loop = asyncio.get_running_loop()

        async def exchange(payload):
            await ws.send_json(payload)
            value = await asyncio.wait_for(ws.receive_json(), 12)
            if value.get("ack") != payload["op"]:
                raise ValueError("响应与请求不匹配")
            return value["data"]

        def request(op, **kwargs):
            future = asyncio.run_coroutine_threadsafe(exchange({"op": op, **kwargs}), loop)
            return future.result(timeout=14)

        generator = None if ws.query_params.get("offline") == "1" else model
        is_suite = ws.query_params.get("suite") == "1"

        def make_tab():
            if is_suite:
                return TabSession(request, generator)
            return TabSession(
                request,
                generator,
                rows=active_rows,
                contacts=active_contacts,
                on_candidate=record_candidate,
            )

        tab = make_tab()
        if not is_suite:
            live_sessions.add(tab)
        try:
            while True:
                cmd = await ws.receive_json()
                if cmd == {"action": "reset"}:
                    live_sessions.discard(tab)
                    tab.close()
                    tab = make_tab()
                    if not is_suite:
                        live_sessions.add(tab)
                elif cmd != {"action": "step"}:
                    await ws.close(code=1008)
                    break
                try:
                    result = await asyncio.to_thread(tab.tick)
                except ModelError as exc:
                    await ws.send_json({"op": "error", "error": str(exc)})
                    continue
                await ws.send_json({"op": "result", "result": result})
        except WebSocketDisconnect:
            pass
        except (TimeoutError, ValueError, KeyError, TypeError, AttributeError):
            await ws.close(code=1008)
        finally:
            live_sessions.discard(tab)
            tab.close()

    app.mount("/sim", StaticFiles(directory=ASSETS), name="sim")
    return app
