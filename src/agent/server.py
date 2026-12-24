"""Loopback-only simulation surface. No routes to read or send desktop messages."""

import threading
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .engine import Agent, Event, ModelError
from .settings import DEMO_CONTACTS

ASSETS = Path(__file__).with_name("web")


class Input(BaseModel):
    chat: str
    text: str = Field(min_length=1, max_length=2000)
    id: str = Field(min_length=1, max_length=72)


def app_for(agent: Agent, llm=False):
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
    lock = threading.Lock()
    logs = {name: [] for name in DEMO_CONTACTS}

    @app.middleware("http")
    async def local_request(request: Request, call_next):
        if request.method != "GET" and (
            request.headers.get("x-agent-demo") != "1"
            or request.headers.get("origin") != "http://" + request.headers.get("host", "")
        ):
            return JSONResponse({"detail": "请从本机调试台操作"}, status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'; base-uri 'none'"
        return response

    def submit(data):
        if data.chat not in logs or not data.text.strip():
            raise HTTPException(400, "请选择演示联系人并输入内容")
        decision = agent.handle(Event(data.id, data.chat, data.text), demo=True)
        item = dict(**asdict(decision), text=data.text, time=datetime.now().strftime("%H:%M"))
        logs[data.chat].append(item)
        del logs[data.chat][:-40]
        return item

    if not llm:
        for text in ("你好，周末有陶艺课吗？", "那费用怎么算？"):
            submit(Input(chat=DEMO_CONTACTS[0], text=text, id=uuid4().hex))

    @app.get("/")
    def home():
        return FileResponse(ASSETS / "index.html")

    @app.get("/state")
    def state():
        with lock:
            return dict(
                chats={name: list(events) for name, events in logs.items()},
                rows=agent.rows,
                model=agent.cfg.model if llm else "",
                contacts=sorted(agent.cfg.contacts),
                history=agent.cfg.history,
            )

    @app.post("/message")
    def message(data: Input):
        with lock:
            try:
                return submit(data)
            except ModelError as exc:
                raise HTTPException(502, str(exc)) from None

    @app.post("/clear")
    def clear(chat: str):
        with lock:
            if chat not in logs:
                raise HTTPException(400, "未知会话")
            agent.memory.clear(chat)
            logs[chat].clear()
            return {"ok": True}

    app.mount("/assets", StaticFiles(directory=ASSETS), name="assets")
    return app
