"""React only to a new tail of incoming messages in an approved private chat."""

import difflib
import hashlib
import json
import time
import unicodedata
from collections import Counter

from dataclasses import replace

from wechat_reader.store import _match_single, _normalize_sender, _normalize_text
from wechat_reader.utils.chat_utils import _is_group_chat_name

from src.action.chat_title import title_reference
from src.models.base import PerceptionResult, SenderType

from .engine import Agent, Decision, Event
from .knowledge import compact
from .whitelist import canonical_contact, contact_key, matches_whitelist


def usable(frame, contacts):
    if not frame or frame.is_group or frame.is_service_account_list or frame.is_empty_chat_view:
        return False
    name = frame.chat_name
    if (
        not matches_whitelist(name, contacts)
        or _is_group_chat_name(name)
        or name in {"服务号", "公众号", "订阅号", "微信团队"}
        or any(fragment in name for fragment in ("...", "…", "⋯"))
    ):
        return False
    key = contact_key(name)
    if sum(contact_key(row.nickname) == key for row in frame.chat_list_items) > 1:
        return False
    ref = title_reference(frame)
    return not (ref and ref.ambiguous) and all(contact_key(m.chat_name) == key for m in frame.messages)


def _same_bubble(a, b, chat):
    if _match_single(a, b, chat):
        return True
    if a.sender_type != b.sender_type or a.message_type != b.message_type or a.message_type != "text":
        return False
    if _normalize_sender(chat, a) != _normalize_sender(chat, b):
        return False
    ta = unicodedata.normalize("NFKC", _normalize_text(a.text))
    tb = unicodedata.normalize("NFKC", _normalize_text(b.text))
    if not ta or not tb:
        return False
    return difflib.SequenceMatcher(None, ta, tb).ratio() >= 0.80


def appended(old, current, chat):
    """Align visible bubbles. A scroll, lost anchor or OCR correction cannot trigger a reply."""
    if not old:
        return current
    if not current:
        return []
    for n in range(min(len(old), len(current)), 0, -1):
        if all(_same_bubble(a, b, chat) for a, b in zip(old[-n:], current[:n])):
            return current[n:]
    # Anchored fallback: tolerates a partial top bubble appearing/disappearing or a single
    # older-bubble OCR glitch as long as the last anchor bubble old[-1] still matches.
    for end_idx in range(len(current) - 1, 0, -1):
        if not _same_bubble(old[-1], current[end_idx], chat):
            continue
        w = min(len(old), end_idx + 1)
        if w < 2:
            continue
        matches = sum(
            _same_bubble(a, b, chat)
            for a, b in zip(old[-w:], current[end_idx + 1 - w : end_idx + 1])
        )
        mismatches = w - matches
        if matches >= 2 and (
            mismatches == 0
            or (w >= 3 and mismatches <= 1 and matches / w >= 0.65)
            or matches / w >= 0.75
        ):
            return current[end_idx + 1 :]
    return []


def signature(frame):
    return [(m.sender_type, m.message_type, m.text, m.account, m.chatroom_id) for m in frame.messages]


def _unchanged_tail(old, current, chat):
    """Verify the bottom incoming burst and its anchor bubble did not change during generation."""
    if not old or not current:
        return False
    if not _same_bubble(old[-1], current[-1], chat):
        return False
    if appended(old, current, chat):
        return False
    tail_other = 0
    for msg in reversed(old):
        if msg.sender_type != SenderType.OTHER or msg.sender == "自己":
            break
        tail_other += 1
    check_n = min(len(old), len(current), tail_other + 1)
    return all(_same_bubble(a, b, chat) for a, b in zip(old[-check_n:], current[-check_n:]))


def frame_event_id(frame):
    # A stable ID protects against a scroll back to the same incoming tail.
    # OCR has no guaranteed WeChat message ID, so prefer skipping identical ambiguous repeats.
    tail = [(m.sender_type.value, m.message_type, m.text, m.timestamp, m.server_id) for m in frame.messages[-6:]]
    return hashlib.sha256(json.dumps(tail, ensure_ascii=False).encode()).hexdigest()


class Monitor:
    def __init__(self, agent: Agent, *, sender=None, refresh=None, switch=None):
        if sender and (not agent.cfg.allow_send or refresh is None):
            raise ValueError("发送需要 AGENT_ALLOW_SEND=1 和复核截图")
        self.agent = agent
        self.sender = sender
        self.refresh = refresh
        self.switch = switch
        self.previous = {}
        self.badges = None
        self.selected = None
        self.pending = {}

    def step(self, frame: PerceptionResult | None):
        if frame is None:
            return Decision("error", "窗口或识别不可用")
        # Upstream's cached frames intentionally have no messages or debug information.
        if not frame.messages and frame.debug_info is None:
            return Decision("idle", "画面未变化")
        name = canonical_contact(frame.chat_name, self.agent.cfg.contacts)
        selected, self.selected = self.selected, None
        unread = selected[1] if selected and contact_key(selected[0]) == contact_key(name) else 0
        if usable(frame, self.agent.cfg.contacts):
            result = self._receive(frame, unread)
            if result.status != "idle":
                return result
        if self.switch and frame.window_rect and frame.scale_factor > 0:
            return self._switch_to_new(frame)
        return Decision("idle", "等待白名单新消息")

    def _switch_to_new(self, frame):
        rows = frame.chat_list_items
        counts = Counter(contact_key(row.nickname) for row in rows)
        if self.badges is None:
            self.badges = {}
            for row in rows:
                self.badges[contact_key(row.nickname)] = self._count(row)
            return Decision("idle", "已记录初始未读数")
        for row in rows:
            name = row.nickname
            key = contact_key(name)
            if (
                not matches_whitelist(name, self.agent.cfg.contacts)
                or counts[key] != 1
                or _is_group_chat_name(name)
                or key == contact_key(frame.chat_name)
                or not name
                or "…" in name
                or "..." in name
            ):
                continue
            count = self._count(row)
            if key in self.badges:
                increase = count - self.badges[key]
            else:
                # A whitelisted chat jumping up from below the fold with a fresh red dot has a same-day (or empty) timestamp;
                # ignore scrolled-in rows clearly stamped from earlier days.
                ts = str(getattr(row, "timestamp", "") or "")
                old_day = any(tok in ts for tok in ("昨天", "前天", "星期", "周", "/", "年", "月"))
                increase = 0 if old_day else count
            if increase > 0:
                if self.switch(frame, row):
                    self.selected = (name, increase)
                    self.badges[key] = count
                    return Decision("switch", f"切换到新增未读会话「{name}」")
                return Decision("failed", f"检测到「{name}」新增未读，但点击切换未生效")
            if increase <= 0:
                self.badges[key] = count
        return Decision("idle", "等待新消息")

    @staticmethod
    def _count(row):
        text = str(row.unread_count)
        return int(text) if text.isdecimal() and 0 < int(text) <= 99 else 0

    def _receive(self, frame, unread):
        chat = canonical_contact(frame.chat_name, self.agent.cfg.contacts)
        if self.badges is not None:
            self.badges[contact_key(chat)] = 0
        if not frame.messages:
            return Decision("idle", "无可见消息")
        old = self.previous.get(chat)
        # Only a newly observed sidebar badge authorizes reading the tail of an unseen chat.
        if unread and old is None:
            fresh = frame.messages[-unread:]
        elif old is None:
            fresh = []
        else:
            fresh = appended(old, frame.messages, chat)
            if not fresh and unread:
                fresh = frame.messages[-unread:]
        self.previous[chat] = frame.messages
        if chat in self.pending:
            event_id, reply, submitted = self.pending[chat]
            if time.monotonic() - submitted > 300:
                del self.pending[chat]
            elif any(m.sender_type == SenderType.SELF and compact(m.text) == compact(reply) for m in fresh):
                self.agent.memory.status(chat, event_id, "confirmed")
                del self.pending[chat]
                if fresh[-1].sender_type == SenderType.SELF:
                    return Decision("confirmed", "已看到本人新气泡")
            else:
                # Keep the last anchor so the eventual confirmation is compared to pre-submit bubbles.
                self.previous[chat] = old
                return Decision("pending", "等待发送确认，未重发")

        # Only answer the consecutive incoming tail after the last manual reply.
        parts = []
        for msg in reversed(fresh):
            if msg.sender_type != SenderType.OTHER or msg.sender == "自己":
                break
            parts.append(msg)
        if not parts:
            return Decision("idle", "无新增来信")
        for part in parts:
            reason = self.agent.reject(Event("", chat, part.text, part.message_type))
            if reason:
                return Decision("blocked", reason)
        event = Event(frame_event_id(frame), chat, "\n".join(m.text for m in reversed(parts)))
        try:
            decision = self.agent.handle(event)
        except Exception:
            # Retry generation on the next full frame only. Never replay a submitted action.
            if old is not None:
                self.previous[chat] = old
            elif unread:
                self.previous.pop(chat, None)
                self.selected = (chat, unread)
            raise
        if self.sender is None or decision.status not in ("draft", "review") or not decision.reply:
            return decision

        checked = self.refresh()
        stale_reason = ""
        if checked is None:
            stale_reason = "复核截图不可用"
        elif not usable(checked, self.agent.cfg.contacts):
            stale_reason = "复核会话不满足白名单私聊条件"
        elif contact_key(checked.chat_name) != contact_key(chat):
            stale_reason = f"发送前窗口已切换至「{checked.chat_name}」"
        elif not _unchanged_tail(frame.messages, checked.messages, chat):
            stale_reason = "生成期间会话出现新消息或变动"

        if stale_reason:
            decision.status = "stale"
            decision.intent = f"{decision.intent}（{stale_reason}）"
        else:
            self.agent.memory.status(chat, event.id, "pending")
            self.pending[chat] = (event.id, decision.reply, time.monotonic())
            ref = title_reference(checked)
            if ref and ref.name != chat:
                ref = replace(ref, name=chat)
            result = self.sender.send(decision.reply, chat_name=chat, reference=ref)
            decision.status = "pending" if result.success or result.unconfirmed else "failed"
            if decision.status == "failed":
                del self.pending[chat]
                if getattr(result, "error", ""):
                    decision.intent = f"{decision.intent}（{str(result.error)[:100]}）"
        self.agent.memory.status(chat, event.id, decision.status)
        return decision
