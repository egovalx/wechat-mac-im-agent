"""Atomic, file-backed hot-reload whitelist for live WeChat watch, CLI, and local UI."""

from __future__ import annotations

import fcntl
import json
import os
import re
import tempfile
import threading
import time
import unicodedata
from pathlib import Path

from wechat_reader.utils.chat_utils import _is_group_chat_name

SYSTEM_CHATS = frozenset({"服务号", "公众号", "订阅号", "微信团队", "文件传输助手"})
EMOJI_RE = re.compile(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]+")


def contact_key(name: str) -> str:
    """Normalize benign OCR jitter (dashes, dots, emojis, CJK spacing) without loosening identity."""
    s = unicodedata.normalize("NFKC", (name or "").strip())
    stripped = EMOJI_RE.sub("", s).strip()
    if stripped:
        s = stripped
    s = re.sub(r"[·・•∙⋅]", "·", s)
    s = re.sub(r"\s*[-‐‑‒–—―－]+\s*", "-", s)
    s = re.sub(r"(?<=[\u4e00-\u9fff])\s+|\s+(?=[\u4e00-\u9fff])", "", s)
    s = re.sub(r"\s+", " ", s)
    return s


def matches_whitelist(name: str, contacts) -> bool:
    key = contact_key(name)
    return bool(key) and any(contact_key(c) == key for c in contacts)


def canonical_contact(name: str, contacts) -> str:
    """Return the matching canonical whitelist spelling if present, otherwise the cleaned name."""
    key = contact_key(name)
    for c in contacts:
        if contact_key(c) == key:
            return c
    return (name or "").strip()


def valid_private_contact(name: str) -> str:
    cleaned = (name or "").strip()
    if not cleaned or len(cleaned) > 64:
        raise ValueError("请输入 1 到 64 字的私聊完整备注名")
    if _is_group_chat_name(cleaned) or cleaned in SYSTEM_CHATS or any(f in cleaned for f in ("...", "…", "⋯")):
        raise ValueError("仅支持添加私聊完整备注名，不可添加群聊、系统号或被截断的名称")
    return cleaned


class WhitelistStore:
    """Thread- and multi-process-safe JSON store with nanosecond mtime hot-reload."""

    def __init__(self, path: Path, seed: frozenset[str] | tuple[str, ...] = ()):
        self.path = path
        self.lock_path = path.with_suffix(".lock")
        self._lock = threading.Lock()
        self._mtime_ns = -1
        self._contacts: list[str] = []
        self._candidates: list[dict] = []
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not self.path.exists():
            initial = []
            for name in sorted(set(seed)):
                try:
                    initial.append(valid_private_contact(name))
                except ValueError:
                    continue
            self._write_locked(initial, [])
        self.reload(force=True)

    @staticmethod
    def _dedupe_contacts(contacts: list[str]) -> list[str]:
        seen: set[str] = set()
        result: list[str] = []
        for c in contacts:
            if not isinstance(c, str) or not c.strip():
                continue
            k = contact_key(c)
            if k and k not in seen:
                seen.add(k)
                result.append(c.strip())
        return result

    def _read_file(self) -> tuple[list[str], list[dict]]:
        try:
            raw = json.loads(self.path.read_text("utf-8"))
            if not isinstance(raw, dict):
                return [], []
            contacts = self._dedupe_contacts(raw.get("contacts", []))
            wl_keys = {contact_key(c) for c in contacts}
            seen_cand: set[str] = set()
            candidates: list[dict] = []
            for item in raw.get("candidates", []):
                if not (isinstance(item, dict) and isinstance(item.get("name"), str) and item["name"].strip()):
                    continue
                ck = contact_key(item["name"])
                if ck in wl_keys or ck in seen_cand:
                    continue
                seen_cand.add(ck)
                candidates.append(item)
            return contacts, candidates[:30]
        except (OSError, json.JSONDecodeError):
            return [], []

    def _write_locked(self, contacts: list[str], candidates: list[dict]) -> None:
        deduped = self._dedupe_contacts(contacts)
        payload = json.dumps(
            {"contacts": deduped, "candidates": candidates[:30]},
            ensure_ascii=False,
            indent=2,
        )
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".wl-", suffix=".tmp")
        try:
            os.chmod(tmp, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, self.path)
            self._mtime_ns = self.path.stat().st_mtime_ns
            self._contacts = deduped
            self._candidates = candidates[:30]
        except Exception:
            Path(tmp).unlink(missing_ok=True)
            raise

    def reload(self, *, force: bool = False) -> bool:
        with self._lock:
            try:
                mtime = self.path.stat().st_mtime_ns
            except OSError:
                return False
            if not force and mtime == self._mtime_ns:
                return False
            self._contacts, self._candidates = self._read_file()
            self._mtime_ns = mtime
            return True

    def current(self) -> frozenset[str]:
        self.reload()
        return frozenset(self._contacts)

    def snapshot(self) -> dict:
        self.reload()
        return {"contacts": list(self._contacts), "candidates": list(self._candidates)}

    def _mutate(self, fn):
        with self._lock, self.lock_path.open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                contacts, candidates = self._read_file()
                contacts, candidates, result = fn(contacts, candidates)
                self._write_locked(contacts, candidates)
                return result
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    def add(self, name: str) -> dict:
        clean = valid_private_contact(name)
        key = contact_key(clean)

        def apply(contacts, candidates):
            existing = next((c for c in contacts if contact_key(c) == key), None)
            added = existing is None
            chosen = existing or clean
            if added:
                contacts.append(clean)
            candidates = [c for c in candidates if contact_key(c["name"]) != key]
            return contacts, candidates, {"name": chosen, "added": added, "contacts": list(contacts)}

        return self._mutate(apply)

    def remove(self, name: str) -> dict:
        clean = (name or "").strip()
        key = contact_key(clean)

        def apply(contacts, candidates):
            before = len(contacts)
            contacts = [c for c in contacts if contact_key(c) != key]
            return contacts, candidates, {"name": clean, "removed": len(contacts) < before, "contacts": list(contacts)}

        return self._mutate(apply)

    def note_candidate(self, name: str, preview: str = "") -> bool:
        """Record a recently seen non-whitelisted private contact so the user can approve with 1 click."""
        try:
            clean = valid_private_contact(name)
        except ValueError:
            return False
        key = contact_key(clean)

        def apply(contacts, candidates):
            if any(contact_key(c) == key for c in contacts):
                return contacts, candidates, False
            now_str = time.strftime("%H:%M")
            existed = any(contact_key(c["name"]) == key for c in candidates)
            candidates = [c for c in candidates if contact_key(c["name"]) != key]
            candidates.insert(0, {"name": clean, "preview": (preview or "")[:60], "seen": now_str})
            return contacts, candidates[:20], not existed

        return self._mutate(apply)

    def clear_candidates(self) -> None:
        self._mutate(lambda contacts, _: (contacts, [], None))
