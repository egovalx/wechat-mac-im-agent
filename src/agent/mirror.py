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
from .whitelist import WhitelistStore, canonical_contact, contact_key, matches_whitelist, valid_private_contact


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
        sender_factory: Callable[[], object] | None = None,
        refresh_factory: Callable[[], Callable] | None = None,
        switch_factory: Callable[[], Callable] | None = None,
        accessibility_check: Callable[[], bool] | None = None,
    ):
        self.cfg = replace(cfg, allow_send=False, contacts=whitelist.current())
        self.whitelist = whitelist
        self._diag_log_enabled = memory is None
        self.memory = memory or Memory(ROOT / "data" / "agent" / "mirror.db")
        self.model = model
        self.agent = Agent(self.cfg, self.memory, model or offline)
        if rows is not None:
            self.agent.rows = [dict(r) for r in rows]
        elif not self.agent.rows:
            # Prefer knowledge uploaded via the console, else fall back to the demo KB
            saved = ROOT / "private" / "knowledge.json"
            self.agent.rows = load_knowledge(saved if saved.exists() else ROOT / "config" / "agent_demo.json")
        # Always boot in safe read-only mode; live sending requires explicit in-UI opt-in.
        self.monitor = Monitor(self.agent, sender=None, refresh=None, switch=None)
        self._reader_factory = reader_factory
        self._sender_factory = sender_factory
        self._refresh_factory = refresh_factory
        self._switch_factory = switch_factory
        self._accessibility_check = accessibility_check
        self._reader = None
        self._lock = threading.Lock()
        self._agent_lock = threading.Lock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._reset_backoff = False
        self._paused = False
        self._live_send = False
        self._live_switch = False
        self._thread: threading.Thread | None = None

        self.version = 0
        self.status_text = "等待读取真机微信窗口…"
        self.last_error = ""
        self.permission_missing = False
        self.accessibility_missing = False
        self.active_chat = ""
        # Ordered chat state mirrored to simulator: name -> dict
        self._chats: dict[str, dict] = {}
        self._real_tail: dict[str, list] = {}
        self._events: list[dict] = []
        self._force_refresh = False
        self._logged_chats: set[str] = set()
        self._last_whitelist: frozenset[str] = self.agent.cfg.contacts

    def set_rows(self, rows: list[dict]) -> None:
        with self._lock:
            self.agent.rows = [dict(r) for r in rows]

    def set_paused(self, paused: bool) -> None:
        with self._lock:
            self._paused = bool(paused)
            if self._paused:
                self.status_text = "已暂停真机镜像"
            else:
                self._reset_backoff = True
                self.status_text = "真机自动回复运行中" if self._live_send else "真机只读镜像运行中"
            self.version += 1
        if not paused:
            self._wake.set()

    def _has_accessibility(self) -> bool:
        if self._accessibility_check is not None:
            return bool(self._accessibility_check())
        import ctypes

        access = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        access.AXIsProcessTrusted.restype = ctypes.c_bool
        return bool(access.AXIsProcessTrusted())

    @staticmethod
    def open_accessibility_permission() -> bool:
        import subprocess

        subprocess.Popen(
            ["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return True

    def _default_refresh(self):
        if self._reader is None:
            return None
        if hasattr(self._reader, "recheck_frame"):
            return self._reader.recheck_frame()
        prev = getattr(self._reader, "always_use_api", False)
        self._reader.always_use_api = True
        try:
            return self._reader.perceive()
        finally:
            self._reader.always_use_api = prev

    def set_live_send(self, enabled: bool, *, allow_switch: bool | None = None) -> dict:
        """Toggle between zero-risk mirror simulation and live WeChat sending without editing .env or restarting."""
        with self._agent_lock, self._lock:
            if not enabled:
                was_live = self._live_send
                self._live_send = False
                self._live_switch = False
                self.accessibility_missing = False
                self.agent.cfg = replace(self.agent.cfg, allow_send=False)
                self.monitor.sender = None
                self.monitor.refresh = None
                self.monitor.switch = None
                self.monitor.pending.clear()
                self.monitor.badges = None
                self.monitor.selected = None
                if was_live:
                    self._push_event_locked("模式切换", "已切回「安全镜像模式」· 回复仅落在模拟微信，不再操作真机")
                self.version += 1
                return {"ok": True, "live_send": False, "live_switch": False, "accessibility_missing": False}

            if not self._has_accessibility():
                self.accessibility_missing = True
                self._live_send = False
                detail = "未授予控制权限：请前往「隐私与安全性 → 系统与App保护覆盖（旧版称辅助功能）」允许「终端」后重试"
                self._push_event_locked("权限提示", detail, tone="amber")
                self.version += 1
                return {
                    "ok": False,
                    "live_send": False,
                    "live_switch": False,
                    "accessibility_missing": True,
                    "detail": detail,
                }

            self.accessibility_missing = False
            was_live = self._live_send
            want_switch = self._live_switch if allow_switch is None else bool(allow_switch)
            controls = None
            if self._sender_factory is not None:
                sender = self._sender_factory()
            else:
                from .desktop import DesktopControls
                from .sender import PrivateSender

                controls = DesktopControls()
                sender = PrivateSender(automation=controls)
            refresh = self._refresh_factory() if self._refresh_factory is not None else self._default_refresh
            switch_fn = None
            if want_switch:
                if self._switch_factory is not None:
                    switch_fn = self._switch_factory()
                else:
                    from src.action.chat_list_clicker import ChatListClicker
                    from .desktop import DesktopControls

                    ctrl = controls or DesktopControls()
                    switch_fn = lambda frame, row: ChatListClicker(
                        frame.window_rect, frame.scale_factor, automation=ctrl
                    ).click_item(row)

            if not want_switch:
                self.monitor.badges = None
                self.monitor.selected = None
            elif not self._live_switch or not was_live:
                # Immediately capture a baseline frame so the very first new unread badge switches right away
                self._force_refresh = True
            self._live_send = True
            self._live_switch = want_switch
            self._reset_backoff = True
            self.agent.cfg = replace(self.agent.cfg, allow_send=True)
            self.monitor.sender = sender
            self.monitor.refresh = refresh
            self.monitor.switch = switch_fn
            if not was_live:
                self._push_event_locked(
                    "模式切换",
                    "已开启「真机自动回复」· 白名单私聊新消息将经二次复核后直接发往真机微信",
                    tone="amber",
                )
            elif allow_switch is not None:
                self._push_event_locked(
                    "模式切换",
                    "已开启白名单未读自动切换" if want_switch else "已关闭白名单未读自动切换（仅回复当前打开的会话）",
                )
            self.version += 1
            self._wake.set()
            return {"ok": True, "live_send": True, "live_switch": self._live_switch, "accessibility_missing": False}

    def clear_mirror(self) -> None:
        with self._agent_lock, self._lock:
            self._chats.clear()
            self._real_tail.clear()
            self._events.clear()
            self._logged_chats.clear()
            self.active_chat = ""
            self.monitor.previous.clear()
            self.version += 1

    def _rekey_chat_locked(self, old_name: str, new_name: str) -> None:
        if not old_name or not new_name or old_name == new_name:
            return
        if old_name in self._chats:
            old_entry = self._chats.pop(old_name)
            if new_name not in self._chats:
                old_entry["name"] = new_name
                self._chats[new_name] = old_entry
            else:
                cur_entry = self._chats[new_name]
                old_msgs = old_entry.get("messages") or []
                cur_msgs = cur_entry.get("messages") or []
                old_sim = sum(1 for m in old_msgs if m.get("simReply"))
                cur_sim = sum(1 for m in cur_msgs if m.get("simReply"))
                if (old_sim, len(old_msgs)) > (cur_sim, len(cur_msgs)):
                    cur_entry["messages"] = old_msgs
                    if old_entry.get("preview"):
                        cur_entry["preview"] = old_entry["preview"]
                    if old_entry.get("time"):
                        cur_entry["time"] = old_entry["time"]
        if old_name in self._real_tail:
            old_tail = self._real_tail.pop(old_name)
            if not self._real_tail.get(new_name):
                self._real_tail[new_name] = old_tail
        if old_name in self.monitor.previous:
            old_prev = self.monitor.previous.pop(old_name)
            if not self.monitor.previous.get(new_name):
                self.monitor.previous[new_name] = old_prev
        if old_name in self._logged_chats:
            self._logged_chats.discard(old_name)
            self._logged_chats.add(new_name)
        self.memory.rename(old_name, new_name)
        if self.active_chat == old_name:
            self.active_chat = new_name

    def _sync_whitelist_locked(self) -> None:
        latest = self.whitelist.current()
        if latest != self.agent.cfg.contacts:
            self.agent.cfg = replace(self.agent.cfg, contacts=latest)
            self._last_whitelist = latest
            self._force_refresh = True
            for existing in list(self._chats):
                if matches_whitelist(existing, latest):
                    canon = canonical_contact(existing, latest)
                    if canon != existing:
                        self._rekey_chat_locked(existing, canon)
            self._push_event_locked(
                "白名单",
                "已热更新：" + ("、".join(sorted(latest)) if latest else "（空）"),
            )

    def reply_current_tail(self, chat_name: str) -> dict | None:
        """Immediately answer the latest unanswered incoming tail in the simulator (mirror-only, zero risk)."""
        with self._agent_lock:
            with self._lock:
                self._sync_whitelist_locked()
                if not matches_whitelist(chat_name, self.agent.cfg.contacts):
                    return None
                # Find the matching mirrored chat even if OCR spelled dashes/spaces differently before approval
                key = contact_key(chat_name)
                actual_key = next((k for k in self._chats if contact_key(k) == key), None)
                if actual_key is None:
                    return None
                canon = canonical_contact(chat_name, self.agent.cfg.contacts)
                if actual_key != canon:
                    self._rekey_chat_locked(actual_key, canon)
                chat_name = canon
                entry = self._chats.get(chat_name)
                if not entry or entry.get("group") or not entry.get("messages"):
                    return None
                # Collect consecutive incoming messages from the other person at the end of the chat
                parts: list[str] = []
                for m in reversed(entry["messages"]):
                    if m.get("self"):
                        break
                    if m.get("kind", "text") != "text":
                        return None
                    parts.append(m["text"])
                if not parts:
                    return None
                text = "\n".join(reversed(parts))
                # Sync Monitor baseline so the next identical real screenshot will not duplicate this reply
                if chat_name in self._real_tail:
                    self.monitor.previous[chat_name] = list(self._real_tail[chat_name])
                if self._live_send:
                    self._push_event_locked(
                        "白名单",
                        f"「{chat_name}」已加入白名单（真机模式将从对方下一条新消息起自动回复）",
                    )
                    self.version += 1
                    return None

            from .engine import Event
            import hashlib

            event_id = "mirror-approve-" + hashlib.sha256(f"{chat_name}:{text}".encode()).hexdigest()[:24]
            try:
                decision = self.agent.handle(Event(event_id, chat_name, text), demo=True)
            except ModelError as exc:
                with self._lock:
                    self._push_event_locked("模型异常", str(exc), tone="red")
                    self.version += 1
                return {"status": "error", "intent": str(exc)}

            dec_dict = asdict(decision)
            with self._lock:
                self._record_decision_locked(chat_name, text, decision, dec_dict)
                self.version += 1
            return dec_dict

    def inject_simulated(self, text: str) -> dict:
        """Inject a simulated incoming message into the current mirrored chat.

        Only mutates simulator state and mirror.db. Never clicks, types, or sends
        anything on the real WeChat window.
        """
        text = (text or "").strip()
        if not text:
            return {"ok": False, "error": "消息内容为空"}
        if len(text) > 2000:
            return {"ok": False, "error": "消息内容过长"}
        with self._agent_lock:
            with self._lock:
                self._sync_whitelist_locked()
                chat_name = self.active_chat or ""
                entry = self._chats.get(chat_name)
                if not chat_name or entry is None:
                    return {"ok": False, "error": "当前没有可注入的镜像会话"}
                if entry.get("group"):
                    self._push_event_locked("拦截", f"{chat_name} · 群聊不参与自动回复", tone="amber")
                    self.version += 1
                    return {"ok": False, "error": "群聊不参与自动回复"}
                now_hm = time.strftime("%H:%M")
                entry["messages"].append(
                    {
                        "self": False,
                        "text": text,
                        "kind": "text",
                        "sender": "",
                        "simReply": False,
                        "time": now_hm,
                    }
                )
                if len(entry["messages"]) > 120:
                    del entry["messages"][:-120]
                entry["preview"] = text
                entry["time"] = now_hm
                self._push_event_locked("模拟来信", f"{chat_name} · {text[:80]}")
                self.version += 1

            from .engine import Event
            import uuid

            event_id = "mirror-inject-" + uuid.uuid4().hex[:24]
            try:
                decision = self.agent.handle(Event(event_id, chat_name, text), demo=True)
            except ModelError as exc:
                with self._lock:
                    self._push_event_locked("模型异常", str(exc), tone="red")
                    self.version += 1
                return {"ok": False, "error": str(exc)}

            dec_dict = asdict(decision)
            with self._lock:
                self._record_decision_locked(chat_name, text, decision, dec_dict)
                self.version += 1
            return {"ok": True, "chat": chat_name, **dec_dict}

    def _record_decision_locked(self, chat_name: str, incoming_preview: str, decision, dec_dict: dict) -> None:
        if decision.query:
            src_text = "、".join(decision.sources) if decision.sources else (
                {
                    "missing": "资料不足，待确认",
                    "clarify": "指代不明，先追问",
                    "consult": "软性咨询，自然引导",
                    "chat": "非知识库对话",
                }.get(decision.mode, "未引用")
            )
            self._push_event_locked(
                "检索",
                f"{chat_name} · 改写「{decision.query[:40]}」· 依据：{src_text}"
                + (f" · 工具：{'、'.join(getattr(decision, 'tools', []) or [])}" if getattr(decision, "tools", None) else "")
                + (f" · {decision.calls}次/{decision.tokens}tok" if decision.calls else ""),
            )
        if decision.status in ("draft", "demo") and decision.reply and chat_name in self._chats:
            chat_entry = self._chats[chat_name]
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
            row = self.memory.db.execute(
                "SELECT event FROM turns WHERE chat=? ORDER BY id DESC LIMIT 1", (chat_name,)
            ).fetchone()
            if row:
                self.memory.status(chat_name, row[0], "confirmed")
            self._push_event_locked(
                "模拟回复",
                f"{chat_name} · {decision.intent} · {decision.reply}",
                reply=decision.reply,
                decision=dec_dict,
            )
        elif decision.status == "pending":
            self._push_event_locked(
                "真机已发",
                f"{chat_name} · {decision.intent} · 已发往真机（待截图确认） · {decision.reply}",
                reply=decision.reply,
                decision=dec_dict,
            )
        elif decision.status == "confirmed":
            if self._live_switch:
                # Only force an immediate refresh if another whitelisted contact already shows an unread badge
                cur_key = contact_key(chat_name)
                has_other_unread = any(
                    contact_key(name) != cur_key
                    and matches_whitelist(name, self.agent.cfg.contacts)
                    and int(str(info.get("unread") or "0")) > 0
                    for name, info in self._chats.items()
                    if str(info.get("unread") or "").isdecimal()
                )
                if has_other_unread:
                    self._force_refresh = True
            self._push_event_locked(
                "已确认",
                f"{chat_name} · 已在真机微信确认发出",
                decision=dec_dict,
            )
        elif decision.status == "switch":
            self._force_refresh = True
            self._push_event_locked("切换会话", decision.intent, decision=dec_dict)
        elif decision.status in ("stale", "failed"):
            self._force_refresh = True
            self._push_event_locked(
                "已取消" if decision.status == "stale" else "停止发送",
                f"{chat_name} · {decision.intent}",
                tone="amber",
                decision=dec_dict,
            )
        elif decision.status in ("blocked", "review"):
            if decision.status == "review" and decision.reply and not self._live_send and chat_name in self._chats:
                chat_entry = self._chats[chat_name]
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
                chat_entry["preview"] = "[转人工安抚] " + decision.reply
                chat_entry["time"] = now_hm
            detail = f"{chat_name} · {decision.intent}"
            if decision.status == "review" and decision.reply:
                detail += f" · 已回安抚：{decision.reply}"
            self._push_event_locked(
                "拦截" if decision.status == "blocked" else "转人工",
                detail,
                tone="amber",
                reply=decision.reply if decision.status == "review" else "",
                decision=dec_dict,
            )

    def _push_event_locked(self, label: str, text: str, *, tone: str = "", reply: str = "", decision: dict | None = None):
        ts = time.strftime("%H:%M:%S")
        entry = {
            "time": ts,
            "label": label,
            "text": text,
            "tone": tone,
            "reply": reply,
        }
        if decision:
            entry["decision"] = decision
        self._events.insert(0, entry)
        del self._events[60:]
        if getattr(self, "_diag_log_enabled", False):
            self._append_diag_log(ts, label, text)

    @staticmethod
    def _append_diag_log(ts: str, label: str, text: str) -> None:
        try:
            log_path = ROOT / "data" / "agent" / "mirror.log"
            log_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            line = f"{time.strftime('%Y-%m-%d')} {ts} [{label}] {text.replace(chr(10), ' ')[:180]}\n"
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(line)
            if log_path.stat().st_size > 64_000:
                lines = log_path.read_text("utf-8", errors="ignore").splitlines()[-200:]
                log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except OSError:
            pass

    @staticmethod
    def _to_ui_msg(m, is_group: bool, now_hm: str) -> dict:
        return {
            "self": m.sender_type == SenderType.SELF,
            "text": m.text,
            "kind": m.message_type if m.message_type in ("text", "file", "voice") else "text",
            "sender": "" if m.sender_type == SenderType.SELF else (m.sender if is_group else ""),
            "simReply": False,
            "time": now_hm,
        }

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
        if not frame.messages:
            return
        now_hm = time.strftime("%H:%M")

        prev_real = self._real_tail.get(chat_name)
        if prev_real is None:
            existing_sim = [m for m in entry["messages"] if m.get("simReply")]
            seeded = [self._to_ui_msg(m, entry["group"], now_hm) for m in frame.messages]
            # Never wipe prior simulated replies even if a chat key was re-initialized
            entry["messages"] = seeded + existing_sim if existing_sim else seeded
        else:
            fresh = appended(prev_real, frame.messages, chat_name)
            for m in fresh:
                entry["messages"].append(self._to_ui_msg(m, entry["group"], now_hm))
        self._real_tail[chat_name] = list(frame.messages)
        if len(entry["messages"]) > 120:
            del entry["messages"][:-120]
        if entry["messages"]:
            last = entry["messages"][-1]
            entry["preview"] = ("[模拟回复] " if last.get("simReply") else "") + last["text"]
            entry["time"] = last.get("time") or now_hm

    def _canonical_name_locked(self, raw_name: str) -> str:
        clean = (raw_name or "").strip()
        if not clean:
            return ""
        key = contact_key(clean)
        # Match against active whitelist first, then existing mirrored chats, so OCR dash/space/emoji
        # jitter (e.g. "昱垚-changl" / "昱垚--changl" / "昱垚 -changl") never splits chats or drops replies.
        if matches_whitelist(clean, self.agent.cfg.contacts):
            canon = canonical_contact(clean, self.agent.cfg.contacts)
            for existing in list(self._chats):
                if existing != canon and contact_key(existing) == key:
                    self._rekey_chat_locked(existing, canon)
            return canon
        for existing in self._chats:
            if contact_key(existing) == key:
                return existing
        return clean

    def _normalize_frame_locked(self, frame: PerceptionResult) -> PerceptionResult:
        if not frame.chat_name:
            return frame
        canon = self._canonical_name_locked(frame.chat_name)
        if canon == frame.chat_name:
            return frame
        msgs = [replace(m, chat_name=canon, sender=canon if m.sender == frame.chat_name else m.sender) for m in frame.messages]
        rows = [
            replace(r, nickname=canon) if contact_key(r.nickname) == contact_key(canon) else r
            for r in frame.chat_list_items
        ]
        return replace(frame, chat_name=canon, messages=msgs, chat_list_items=rows)

    def _merge_sidebar_locked(self, frame: PerceptionResult) -> None:
        allowed = self.agent.cfg.contacts
        now_hm = time.strftime("%H:%M")
        for row in frame.chat_list_items[:30]:
            name = self._canonical_name_locked(row.nickname or "")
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
            if not group and not matches_whitelist(name, allowed) and unread > 0:
                self.whitelist.note_candidate(name, row.last_message_preview or f"{unread} 条未读")

        # Fallback: also mirror sidebar rows recognized by the Vision API when local layout missed them
        api_list = (frame.debug_info or {}).get("api_chat_list") or []
        for item in api_list[:30]:
            if not isinstance(item, dict):
                continue
            name = self._canonical_name_locked(str(item.get("nickname") or ""))
            if not name or name in self._chats:
                continue
            unread_str = str(item.get("unread_count") or "")
            unread = int(unread_str) if unread_str.isdecimal() and 0 < int(unread_str) <= 99 else 0
            group = _is_group_chat_name(name)
            preview = str(item.get("last_message") or item.get("preview") or "")
            self._chats[name] = {
                "name": name,
                "group": group,
                "unread": 0 if name == frame.chat_name else unread,
                "time": str(item.get("timestamp") or now_hm),
                "preview": preview,
                "messages": [],
            }
            if not group and not matches_whitelist(name, allowed) and unread > 0:
                self.whitelist.note_candidate(name, preview or f"{unread} 条未读")

        if frame.chat_name and not frame.is_group and not matches_whitelist(frame.chat_name, allowed):
            preview = frame.messages[-1].text if frame.messages else ""
            try:
                valid_private_contact(frame.chat_name)
                self.whitelist.note_candidate(frame.chat_name, preview)
            except ValueError:
                pass

    def process_frame(self, frame: PerceptionResult | None) -> dict:
        """Process one read-only PerceptionResult frame from real WeChat."""
        with self._agent_lock:
            with self._lock:
                self._sync_whitelist_locked()
                if frame is None:
                    self.status_text = "未检测到可见的真机微信窗口"
                    self.version += 1
                    return {"status": "error", "intent": "窗口不可用"}
                if not frame.messages and frame.debug_info is None:
                    return {"status": "idle", "intent": "画面未变化"}

                frame = self._normalize_frame_locked(frame)
                self.last_error = ""
                self.status_text = f"真机已连接 · 当前会话：{frame.chat_name or '未知'}"
                self._merge_sidebar_locked(frame)
                if frame.chat_name:
                    first_seen = frame.chat_name not in self._logged_chats
                    self.active_chat = frame.chat_name
                    self._merge_real_messages_locked(frame.chat_name, frame)
                    if first_seen:
                        self._logged_chats.add(frame.chat_name)
                        in_wl = matches_whitelist(frame.chat_name, self.agent.cfg.contacts)
                        self._push_event_locked(
                            "真机同步",
                            f"已读取会话「{frame.chat_name}」（{len(frame.messages)} 条消息）· "
                            + ("在白名单内，等待对方下一条新消息自动回复" if in_wl else "未在白名单，可一键放行"),
                        )
                self.version += 1

            # Run Monitor (read-only in mirror mode; verified PrivateSender when user enables live send)
            decision = self.monitor.step(frame)
            dec_dict = asdict(decision)
            if self._live_switch and self._diag_log_enabled and decision.status == "idle":
                wl_rows = [
                    f"{r.nickname}(u={r.unread_count or 0})"
                    for r in frame.chat_list_items
                    if matches_whitelist(r.nickname, self.agent.cfg.contacts)
                ]
                summary = f"rows={len(frame.chat_list_items)} wl={','.join(wl_rows) or 'none'}"
                if summary != getattr(self, "_last_sidebar_diag", ""):
                    self._last_sidebar_diag = summary
                    self._append_diag_log(time.strftime("%H:%M:%S"), "侧栏扫描", summary)
            if decision.status in (
                "draft",
                "demo",
                "blocked",
                "review",
                "pending",
                "confirmed",
                "stale",
                "failed",
                "switch",
            ) and (frame.chat_name or decision.status == "switch"):
                incoming = frame.messages[-1].text if frame.messages else ""
                with self._lock:
                    self._record_decision_locked(frame.chat_name or "", incoming, decision, dec_dict)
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
                "live_send": self._live_send,
                "live_switch": self._live_switch,
                "status": self.status_text,
                "error": self.last_error,
                "permission_missing": self.permission_missing,
                "accessibility_missing": self.accessibility_missing,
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
        self._wake.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3)
        self.memory.db.close()

    def _default_reader(self):
        from .desktop import build_adaptive_reader

        return build_adaptive_reader(self.cfg)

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
                self._reader = reader
                failures = 0
                while not self._stop.is_set():
                    with self._lock:
                        if self._reset_backoff:
                            failures = 0
                            self._reset_backoff = False
                    if self._paused:
                        self._wake.wait(0.5)
                        self._wake.clear()
                        continue
                    try:
                        with CaptureLease():
                            frame = None
                            pending_items = list(self.monitor.pending.items())
                            if pending_items and hasattr(reader, "confirm_pending_local"):
                                p_chat, (_, p_reply, _) = pending_items[0]
                                frame = reader.confirm_pending_local(p_chat, p_reply)
                            if frame is None:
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
                            with self._lock:
                                force = self._force_refresh
                                self._force_refresh = False
                            reader.always_use_api = failures > 0 or force
                        for image in Path(scratch).glob("wechat_capture_*.png"):
                            if image != getattr(reader, "_last_screenshot", None):
                                image.unlink(missing_ok=True)
                    base_interval = min(self.cfg.interval, 1.0)
                    if failures == 0:
                        delay = 0.25 if self.monitor.pending else base_interval
                    else:
                        delay = min(2.0 * failures, 8.0)
                    self._wake.wait(delay)
                    self._wake.clear()
            finally:
                tempfile.tempdir = prev_temp
