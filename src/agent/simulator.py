"""Isolated WeChat test surface. All I/O terminates in the requesting browser tab."""

import asyncio
from dataclasses import asdict, replace
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from src.action.chat_list_clicker import ChatListClicker
from src.action.system_automation import SystemAutomation
from src.models.base import ChatListItem, ChatMessage, PerceptionResult, Rect, SenderType

from .engine import Agent, LanguageModel, ModelError, offline
from .knowledge import knowledge as load_knowledge
from .memory import Memory
from .monitor import Monitor
from .sender import PrivateSender
from .settings import Settings

ASSETS = Path(__file__).with_name("sim")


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
        if 'keystroke "v" using command down' in script:
            done = self.request("paste", text=self.clip)
        elif 'keystroke "c" using command down' in script:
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
    def __init__(self, request, model=None):
        self.request = request
        self.memory = Memory(":memory:")
        # Never inherit desktop contacts, private knowledge paths or permission settings.
        cfg = replace(Settings.load(demo=True, isolated=True), allow_send=True)
        self.controls = TabControls(request)
        self.monitor = Monitor(
            Agent(cfg, self.memory, model or offline),
            sender=TabSender(self.controls),
            refresh=lambda: self.read("recheck"),
            switch=self.switch,
        )

    def switch(self, frame, row):
        return ChatListClicker(frame.window_rect, frame.scale_factor, automation=self.controls).click_item(row)

    def read(self, action="read"):
        return visible_frame(self.request(action))

    def tick(self):
        frame = self.read()
        decision = self.monitor.step(frame)
        return {**asdict(decision), "chat": frame.chat_name, "bubbles": len(frame.messages)}

    def close(self):
        self.memory.db.close()


def simulator_app(*, llm=False):
    # Only the local process owner can opt in. The page cannot enable cloud access on its own.
    model = LanguageModel(Settings.load(demo=True)) if llm else None
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    @app.middleware("http")
    async def protect(request, call_next):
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
        return {"model": model.cfg.model if model else "offline", "cloud": bool(model)}

    @app.get("/knowledge")
    def kb_rows():
        cfg = Settings.load(demo=True, isolated=True)
        return [
            {
                "title": row["title"],
                "question": row.get("question", ""),
                "answer": row["answer"],
                "unit_price": row.get("unit_price"),
                "verbatim": bool(row.get("verbatim", False)),
            }
            for row in load_knowledge(cfg.knowledge)
        ]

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
        tab = TabSession(request, generator)
        try:
            while True:
                cmd = await ws.receive_json()
                if cmd == {"action": "reset"}:
                    tab.close()
                    tab = TabSession(request, generator)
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
            tab.close()

    app.mount("/sim", StaticFiles(directory=ASSETS), name="sim")
    return app
