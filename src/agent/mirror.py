"""Read-only real-WeChat mirror bridge: reads real WeChat, replies ONLY in the simulator."""

from __future__ import annotations

import logging
import tempfile
import threading
import time
from dataclasses import asdict, replace
from pathlib import Path
from typing import Callable

from wechat_reader.utils.chat_utils import _is_group_chat_name

from src.models.base import PerceptionResult, SenderType

from .engine import Agent, LanguageModel, ModelError, offline
from .knowledge import knowledge as load_knowledge
from .memory import Memory
from .monitor import Monitor, appended
from .settings import ROOT, Settings
from .whitelist import WhitelistStore, valid_private_contact


class MirrorBridge:
    """Safely read real macOS WeChat frames and mirror them + AI replies into the simulator.

    Zero-risk guarantee:
      - Never instantiates PrivateSender, DesktopControls, or ChatListClicker.
      - Never clicks, types, focuses, or touches the OS clipboard on real WeChat.
      - All generated replies live solely inside the local simulator UI and mirror.db.
    """

    def __init__(
        self,
        cfg: Settings,
        *,
        whitelist: WhitelistStore,
        model=None,
        memory: Memory | None = None,
        reader_factory: Callable[[], object] | None = None,
        rows: list[dict] | None = None,
    ):
        self.cfg = replace(cfg, allow_send=False, contacts=whitelist.current())
        self.whitelist = whitelist
        self.memory = memory or Memory(ROOT / "data" / "agent" / "mirror.db")
        self.model = model
        self.agent = Agent(self.cfg, self.memory, model or offline)
        if rows is not None:
            self.agent.rows = [dict(r) for r in rows]
        elif not self.agent.rows:
            # Fall back to demo KB if user has not configured AGENT_KNOWLEDGE yet
            self.agent.rows = load_knowledge(ROOT / "config" / "agent_demo.json")
        # Strictly read-only Monitor: sender=None, switch=None
        self.monitor = Monitor(self.agent, sender=None, refresh=None, switch=None)
        self._reader_factory = reader_factory
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._paused = False
        self._thread: threading.Thread | None = None

        self.version = 0
        self.status_text = "等待读取真机微信窗口…"
        self.last_error = ""
        self.permission_missing = False
        self.active_chat = ""
        # Ordered chat state mirrored to simulator: name -> dict
        self._chats: dict[str, dict] = {}
        self._real_tail: dict[str, list] = {}
        self._events: list[dict] = []

    def set_rows(self, rows: list[dict]) -> None:
        with self._lock:
            self.agent.rows = [dict(r) for r in rows]

    def set_paused(self, paused: bool) -> None:
        with self._lock:
            self._paused = bool(paused)
            self.status_text = "已暂停真机镜像" if self._paused else "真机只读镜像运行中"
            self.version += 1

    def clear_mirror(self) -> None:
        with self._lock:
            self._chats.clear()
            self._real_tail.clear()
            self._events.clear()
            self.active_chat = ""
            self.monitor.previous.clear()
            self.version += 1

    def _sync_whitelist_locked(self) -> None:
        latest = self.whitelist.current()
        if latest != self.agent.cfg.contacts:
            self.agent.cfg = replace(self.agent.cfg, contacts=latest)

    def _push_event_locked(self, label: str, text: str, *, tone: str = "", reply: str = "", decision: dict | None = None):
        entry = {
            "time": time.strftime("%H:%M:%S"),
            "label": label,
            "text": text,
            "tone": tone,
            "reply": reply,
        }
        if decision:
            entry["decision"] = decision
        self._events.insert(0, entry)
        del self._events[60:]

    def _merge_real_messages_locked(self, chat_name: str, frame: PerceptionResult) -> None:
        entry = self._chats.setdefault(
            chat_name,
            {
                "name": chat_name,
                "group": bool(frame.is_group or _is_group_chat_name(chat_name)),
                "unread": 0,
                "time": time.strftime("%H:%M"),
                "preview": "",
                "messages": [],
            },
        )
        entry["group"] = bool(frame.is_group or _is_group_chat_name(chat_name))
        entry["unread"] = 0
        now_hm = time.strftime("%H:%M")

        prev_real = self._real_tail.get(chat_name)
        if prev_real is None:
            fresh = list(frame.messages)
            # First time seeing this chat: replace seed messages with real visible history
            entry["messages"] = [
                {
                    "self": m.sender_type == SenderType.SELF,
                    "text": m.text,
                    "kind": m.message_type if m.message_type in ("text", "file", "voice") else "text",
                    "sender": "" if m.sender_type == SenderType.SELF else (m.sender if entry["group"] else ""),
                    "simReply": False,
                    "time": now_hm,
                }
                for m in fresh
            ]
        else:
            fresh = appended(prev_real, frame.messages, chat_name)
            for m in fresh:
                entry["messages"].append(
                    {
                        "self": m.sender_type == SenderType.SELF,
                        "text": m.text,
                        "kind": m.message_type if m.message_type in ("text", "file", "voice") else "text",
                        "sender": "" if m.sender_type == SenderType.SELF else (m.sender if entry["group"] else ""),
                        "simReply": False,
                        "time": now_hm,
                    }
                )
        self._real_tail[chat_name] = list(frame.messages)
        if len(entry["messages"]) > 120:
            del entry["messages"][:-120]
        if entry["messages"]:
            entry["preview"] = entry["messages"][-1]["text"]
            entry["time"] = entry["messages"][-1].get("time") or now_hm

    def _merge_sidebar_locked(self, frame: PerceptionResult) -> None:
        allowed = self.agent.cfg.contacts
        now_hm = time.strftime("%H:%M")
        for row in frame.chat_list_items[:30]:
            name = (row.nickname or "").strip()
            if not name:
                continue
            unread_str = str(row.unread_count)
            unread = int(unread_str) if unread_str.isdecimal() and 0 < int(unread_str) <= 99 else 0
            group = _is_group_chat_name(name)
            entry = self._chats.setdefault(
                name,
                {
                    "name": name,
                    "group": group,
                    "unread": unread,
                    "time": row.timestamp or now_hm,
                    "preview": row.last_message_preview or "",
                    "messages": [],
                },
            )
            if name != frame.chat_name:
                entry["unread"] = unread
                if row.last_message_preview:
                    entry["preview"] = row.last_message_preview
                if row.timestamp:
                    entry["time"] = row.timestamp
            if not group and name not in allowed and unread > 0:
                self.whitelist.note_candidate(name, row.last_message_preview or f"{unread} 条未读")

        if frame.chat_name and not frame.is_group and frame.chat_name not in allowed:
            preview = frame.messages[-1].text if frame.messages else ""
            try:
                valid_private_contact(frame.chat_name)
                self.whitelist.note_candidate(frame.chat_name, preview)
            except ValueError:
                pass

    def process_frame(self, frame: PerceptionResult | None) -> dict:
        """Process one read-only PerceptionResult frame from real WeChat."""
        with self._lock:
            self._sync_whitelist_locked()
            if frame is None:
                self.status_text = "未检测到可见的真机微信窗口"
                self.version += 1
                return {"status": "error", "intent": "窗口不可用"}
            if not frame.messages and frame.debug_info is None:
                return {"status": "idle", "intent": "画面未变化"}

            self.last_error = ""
            self.status_text = f"真机已连接 · 当前会话：{frame.chat_name or '未知'}"
            self._merge_sidebar_locked(frame)
            if frame.chat_name:
                self.active_chat = frame.chat_name
                self._merge_real_messages_locked(frame.chat_name, frame)

            # Run Monitor strictly read-only to decide whether a new incoming message warrants an AI reply
            decision = self.monitor.step(frame)
            dec_dict = asdict(decision)
            if decision.status == "draft" and decision.reply and frame.chat_name:
                # Confirm the simulated reply in mirror.db so multi-turn follow-ups preserve full context!
                chat_entry = self._chats[frame.chat_name]
                now_hm = time.strftime("%H:%M")
                chat_entry["messages"].append(
                    {
                        "self": True,
                        "text": decision.reply,
                        "kind": "text",
                        "sender": "",
                        "simReply": True,
                        "time": now_hm,
                    }
                )
                chat_entry["preview"] = "[模拟回复] " + decision.reply
                chat_entry["time"] = now_hm
                # Mark latest mirror turn confirmed so next follow-up knows what was answered in simulator
                row = self.memory.db.execute(
                    "SELECT event FROM turns WHERE chat=? ORDER BY id DESC LIMIT 1", (frame.chat_name,)
                ).fetchone()
                if row:
                    self.memory.status(frame.chat_name, row[0], "confirmed")
                self._push_event_locked(
                    "模拟回复",
                    f"{frame.chat_name} · {decision.intent} · {decision.reply}",
                    reply=decision.reply,
                    decision=dec_dict,
                )
            elif decision.status in ("blocked", "review"):
                self._push_event_locked(
                    "拦截" if decision.status == "blocked" else "转人工",
                    f"{frame.chat_name} · {decision.intent}",
                    tone="amber",
                    decision=dec_dict,
                )

            self.version += 1
            return dec_dict

    def state_snapshot(self) -> dict:
        with self._lock:
            self._sync_whitelist_locked()
            ordered = []
            if self.active_chat and self.active_chat in self._chats:
                ordered.append(self._chats[self.active_chat])
            for name, item in self._chats.items():
                if name != self.active_chat:
                    ordered.append(item)
            wl = self.whitelist.snapshot()
            return {
                "version": self.version,
                "paused": self._paused,
                "status": self.status_text,
                "error": self.last_error,
                "permission_missing": self.permission_missing,
                "active": self.active_chat,
                "items": ordered,
                "events": list(self._events[:40]),
                "contacts": wl["contacts"],
                "candidates": wl["candidates"],
            }

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run_loop, name="wechat-mirror", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3)
        self.memory.db.close()

    def _default_reader(self):
        from src.perception.bot_pipeline import BotPerceptionPipeline

        from .desktop import VisionClient, profile

        reader = BotPerceptionPipeline(profile(self.cfg.layout))
        reader._api_client = VisionClient(self.cfg)
        # Mac WeChat 4.x allows compact chat widths (~640-780pt), while login QR is ~280x380.
        if hasattr(reader, "capture"):
            reader.capture.min_effective_width = 620
            reader.capture.min_effective_height = 500
        return reader

    @staticmethod
    def open_screen_permission() -> bool:
        import subprocess
        import Quartz

        Quartz.CGRequestScreenCaptureAccess()
        subprocess.Popen(
            ["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return True

    def _run_loop(self) -> None:
        import Quartz
        from wechat_reader.capture_lease import CaptureBusy, CaptureLease

        logging.disable(logging.WARNING)
        logging.getLogger("wechat_reader").setLevel(logging.CRITICAL)
        if self._reader_factory is None and not Quartz.CGPreflightScreenCaptureAccess():
            with self._lock:
                self.permission_missing = True
                self.last_error = "未授予「屏幕录制」权限：点击右侧按钮前往系统设置勾选「终端」后重开即可"
                self.status_text = self.last_error
                self._push_event_locked("权限提示", self.last_error, tone="amber")
                self.version += 1
            while not self._stop.is_set() and not Quartz.CGPreflightScreenCaptureAccess():
                self._stop.wait(2.5)
            if self._stop.is_set():
                return
            with self._lock:
                self.permission_missing = False
                self.last_error = ""
                self.status_text = "屏幕录制权限已就绪，正在读取真机微信…"
                self.version += 1

        base = ROOT / "data" / "agent"
        base.mkdir(parents=True, exist_ok=True, mode=0o700)
        with tempfile.TemporaryDirectory(dir=base) as scratch:
            prev_temp = tempfile.tempdir
            tempfile.tempdir = scratch
            try:
                reader = self._reader_factory() if self._reader_factory else self._default_reader()
                failures = 0
                while not self._stop.is_set():
                    if self._paused:
                        self._stop.wait(0.5)
                        continue
                    try:
                        with CaptureLease():
                            frame = reader.perceive()
                            res = self.process_frame(frame)
                            failures = failures + 1 if res.get("status") == "error" else 0
                    except CaptureBusy:
                        with self._lock:
                            self.status_text = "真机微信正由其他采集任务占用，稍后重试"
                            self.version += 1
                        failures += 1
                    except ModelError as exc:
                        with self._lock:
                            self.last_error = str(exc)
                            self._push_event_locked("模型异常", str(exc), tone="red")
                            self.version += 1
                        failures += 1
                    except Exception as exc:
                        name = type(exc).__name__
                        detail = (
                            str(exc)
                            if name in ("WeChatNotReadyError", "WindowNotFoundError", "CaptureValidationError")
                            else f"真机读取暂停（{name}），请检查屏幕录制权限与微信窗口"
                        )
                        with self._lock:
                            self.last_error = detail
                            self.status_text = detail
                            self.version += 1
                        failures += 1
                    finally:
                        if hasattr(reader, "always_use_api"):
                            reader.always_use_api = failures > 0
                        for image in Path(scratch).glob("wechat_capture_*.png"):
                            if image != getattr(reader, "_last_screenshot", None):
                                image.unlink(missing_ok=True)
                    delay = min(self.cfg.interval * 2 ** min(failures, 3), max(20.0, self.cfg.interval))
                    self._stop.wait(delay)
            finally:
                tempfile.tempdir = prev_temp
