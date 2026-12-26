"""Bounded per-chat history and explicit, durable preferences."""

import json
import re
import sqlite3
from pathlib import Path

from .vault import Vault

# Only save what the contact volunteers. Never learn facts from generated text.
FACTS = {
    "称呼": (
        r"(?:以后|之后|后面|平时|平时你可以|你可以|你以后|你就|你就直接|你就喊|直接|请|麻烦|记得|要|都|就)*"
        r"(?:叫我|喊我|称呼我为?|管我叫|我叫|我的名字叫|我的名字是)"
        r"(?!什么|谁|啥|哪位|怎么)([\u4e00-\u9fffA-Za-z0-9]{1,12}?)(?:就好|就行|吧|哦|呀|哈|啦|呗|好了|就可以了)?"
    ),
    "偏好": r"(?:我(?:平时|比较|更|最)?喜欢|我偏好|我习惯)(?!什么|啥|哪)([^，,。！？!?\n吗么呢]{1,32})",
    "备注": r"(?:请|帮我|你)?记住[：:,， ]?(?!.*(?:吗|么|呢|什么|啥|没|哪))([^，,。！？!?\n]{1,48})",
}


def learn(text):
    updates = {}
    for phrase in re.split(r"[，,。！!\n]", text):
        cleaned = phrase.strip()
        if not cleaned:
            continue
        for label, pattern in FACTS.items():
            if label == "称呼" and re.search(r"[吗么呢?？]|什么|谁|啥", cleaned):
                continue
            match = re.fullmatch(pattern, cleaned)
            if match and match[1].strip():
                updates[label] = match[1].strip()
    return updates


# 收件信息（快递到付用）：只在来信明确像收件信息时才记——带 11 位手机号，或带「收件人 / 收件地址」字样。
PHONE_RE = re.compile(r"(?<!\d)(1[3-9]\d{9})(?!\d)")
SHIPPING_NAME_LABEL = r"(?:收件人|收货人|联系人|姓名|名字)"
SHIPPING_ADDR_LABEL = r"(?:收件地址|收货地址|地址)"
SHIPPING_TRIGGER_RE = re.compile(r"收件人|收货人|收件地址|收货地址|收件信息|收货信息")
SHIPPING_QUESTION_RE = re.compile(r"什么|啥|多少|哪|谁|吗|呢|怎么|几")


def sensitive_text(text):
    """会落库加密的文本：手机号、「收件人：」摘要标签、带标签的收件/收货地址（登记回复和查询回复里都有）。"""
    return bool(text) and (bool(PHONE_RE.search(text)) or bool(re.search(r"收件人[：:]|(?:收件地址|收货地址)[：:]", text)))


def parse_shipping(text):
    """Parse 收件人 / 电话 / 地址 out of one incoming message. None when it does not look like shipping info."""
    cleaned = re.sub(r"\s+", " ", text or "").strip()
    phone = PHONE_RE.search(cleaned)
    if not phone and not SHIPPING_TRIGGER_RE.search(cleaned):
        return None
    # 带问句的是在打听（「我的地址是什么」「收件人电话多少」），不是来留收件信息的
    if SHIPPING_QUESTION_RE.search(cleaned):
        return None
    name = ""
    hit = re.search(SHIPPING_NAME_LABEL + r"\s*[：:]?\s*(?:是)?\s*([^\s，,。;；:：0-9]{1,12})", cleaned)
    if hit:
        name = hit.group(1)
    address = ""
    hit = re.search(SHIPPING_ADDR_LABEL + r"\s*[：:]?\s*(?:是|在)?\s*(.+)$", cleaned)
    if hit:
        address = hit.group(1)
    phone_value = phone.group(1) if phone else ""
    if phone:
        before, after = cleaned[: phone.start()], cleaned[phone.end() :]
        if not name:
            candidate = re.sub(SHIPPING_NAME_LABEL + r"\s*[：:]?", "", before)
            tokens = [t for t in re.split(r"[，,。;；:：\s]+", candidate) if t]
            if tokens and len(tokens[-1]) <= 12 and not re.search(r"\d", tokens[-1]):
                name = tokens[-1]
        if not address:
            address = after if after.strip(" ，,。;；:：") else before
    address = PHONE_RE.sub("", address).strip(" ，,。;；:：")
    name = name.strip(" ，,。;；:：")
    if not (name or phone_value or address):
        return None
    return {"收件人": name, "电话": phone_value, "地址": address}


def shipping_summary(info):
    return "；".join(f"{label}：{info[label]}" for label in ("收件人", "电话", "地址") if info.get(label))


def merge_shipping(facts, update):
    """Merge a parsed 收件信息 into facts['收件信息']（空字段沿用已登记的内容）。"""
    merged = {"收件人": "", "电话": "", "地址": ""}
    for label in merged:
        old = re.search(label + r"[：:]\s*([^；;]+)", facts.get("收件信息") or "")
        if old:
            merged[label] = old.group(1).strip()
    merged.update({k: v for k, v in update.items() if v})
    facts["收件信息"] = shipping_summary(merged)
    return facts["收件信息"]


# 称呼边界：收件信息里的「收件人」是快递收件人，不是对方本人的称呼。
# 生成模型容易把「收件人：廖某」当成称呼、再按名字猜性别（真机 16:56 叫出了「廖姐」），
# 所以给模型的【记忆】不带收件人/电话/地址原文（登记和查询本来就走确定性分支），
# 回复里万一还是带出「收件人姓氏 + 姐/哥/先生/女士…」也直接剥掉。
_TITLE_WORDS = "姐|哥|先生|女士|小姐|老板|阿姨|叔叔|同学|总"
_SHIPPING_NAME_RE = re.compile(r"收件人[：:]\s*([^\s；;，,]+)")


def masked_facts(facts):
    """给生成模型的【记忆】：收件信息只留「已登记」标记，不带收件人/电话/地址原文。"""
    if not facts.get("收件信息"):
        return facts
    return {**facts, "收件信息": "已登记（收件人、电话、地址由系统单独保管）"}


def shipping_recipient(facts):
    match = _SHIPPING_NAME_RE.search(facts.get("收件信息") or "")
    return match[1] if match else ""


def strip_invented_title(reply, facts):
    """facts 里没有明确「称呼」时，剥掉按收件人姓氏猜出来的称呼（廖姐、廖女士、廖先生…）。"""
    if not reply or "称呼" in facts:
        return reply
    name = shipping_recipient(facts)
    if not name:
        return reply
    stripped = reply
    for surname in sorted({name, name[0]}, key=len, reverse=True):
        stripped = re.sub(rf"{re.escape(surname)}(?:{_TITLE_WORDS})[，,、！!～~。\s]*", "", stripped)
    return stripped.strip() or reply


class Memory:
    def __init__(self, path: Path | str):
        if isinstance(path, Path):
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS contacts(
                chat TEXT PRIMARY KEY, facts TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS turns(
                id INTEGER PRIMARY KEY, chat TEXT NOT NULL, event TEXT NOT NULL,
                question TEXT NOT NULL, answer TEXT NOT NULL, status TEXT NOT NULL,
                UNIQUE(chat, event));
            CREATE INDEX IF NOT EXISTS by_chat ON turns(chat, id);
        """)
        self.vault = Vault.for_db(path)
        self._migrate_plaintext()
        self._backfill_shipping()

    def _dump_facts(self, facts):
        stored = dict(facts)
        info = stored.get("收件信息")
        if isinstance(info, str) and info:
            stored["收件信息"] = self.vault.encrypt(info)
        return json.dumps(stored, ensure_ascii=False)

    def _load_facts(self, raw):
        facts = json.loads(raw)
        info = facts.get("收件信息")
        if isinstance(info, str) and info:
            facts["收件信息"] = self.vault.decrypt(info)
        return facts

    def _migrate_plaintext(self):
        """旧库里明文存的收件信息 / 含手机号的对话，打开库时一次性补加密。"""
        with self.db:
            for rid, question, answer in self.db.execute("SELECT id, question, answer FROM turns").fetchall():
                new_q = self.vault.encrypt(question) if sensitive_text(question) else question
                new_a = self.vault.encrypt(answer) if sensitive_text(answer) else answer
                if new_q != question or new_a != answer:
                    self.db.execute("UPDATE turns SET question=?, answer=? WHERE id=?", (new_q, new_a, rid))
            for chat, raw in self.db.execute("SELECT chat, facts FROM contacts").fetchall():
                try:
                    facts = json.loads(raw)
                except ValueError:
                    continue
                info = facts.get("收件信息")
                if isinstance(info, str) and info and not info.startswith("enc:v1:"):
                    self.db.execute(
                        "UPDATE contacts SET facts=? WHERE chat=?",
                        (json.dumps({**facts, "收件信息": self.vault.encrypt(info)}, ensure_ascii=False), chat),
                    )

    def _backfill_shipping(self):
        """对话里已经发过收件信息、但当时还没有登记功能的：打开库时把最近一条补登记进 contacts（加密存）。
        真机 16:20 发过一条地址（留在 turns 101），新功能上线后 contacts 仍是空的，问「我的地址是什么」会说没登记过。"""
        chats = [row[0] for row in self.db.execute("SELECT DISTINCT chat FROM turns").fetchall()]
        with self.db:
            for chat in chats:
                row = self.db.execute("SELECT facts FROM contacts WHERE chat=?", (chat,)).fetchone()
                facts = self._load_facts(row[0]) if row else {}
                if facts.get("收件信息"):
                    continue
                for (question,) in self.db.execute(
                    "SELECT question FROM turns WHERE chat=? ORDER BY id DESC LIMIT 50", (chat,)
                ).fetchall():
                    info = parse_shipping(self.vault.decrypt(question))
                    if info:
                        merge_shipping(facts, info)
                        self.db.execute("INSERT OR REPLACE INTO contacts VALUES(?,?)", (chat, self._dump_facts(facts)))
                        break

    def seen(self, chat, event):
        # Only the newest turn counts as a replay: a frame re-read right after it was answered (or after a
        # restart) matches the latest turn and stays blocked, while an older fingerprint that reappears later
        # (same wording after the WeChat history was cleared) is a new message instead of a duplicate.
        row = self.db.execute("SELECT event FROM turns WHERE chat=? ORDER BY id DESC LIMIT 1", (chat,)).fetchone()
        return row is not None and row[0] == event

    def context(self, chat, limit):
        row = self.db.execute("SELECT facts FROM contacts WHERE chat=?", (chat,)).fetchone()
        turns = self.db.execute(
            """SELECT question, CASE WHEN status IN ('demo','confirmed') THEN answer ELSE '' END
               FROM turns WHERE chat=? ORDER BY id DESC LIMIT ?""",
            (chat, limit),
        ).fetchall()
        return (self._load_facts(row[0]) if row else {}), [
            (self.vault.decrypt(q), self.vault.decrypt(a)) for q, a in turns[::-1]
        ]

    def record(self, chat, event, text, answer, status, facts):
        with self.db:
            # An old fingerprint can come back as a new message (same wording after the history was cleared):
            # replace its stale row so UNIQUE(chat, event) keeps holding and the turn order stays current.
            self.db.execute("DELETE FROM turns WHERE chat=? AND event=?", (chat, event))
            self.db.execute(
                "INSERT INTO turns(chat,event,question,answer,status) VALUES(?,?,?,?,?)",
                (
                    chat,
                    event,
                    self.vault.encrypt(text) if sensitive_text(text) else text,
                    self.vault.encrypt(answer) if sensitive_text(answer) else answer,
                    status,
                ),
            )
            self.db.execute("INSERT OR REPLACE INTO contacts VALUES(?,?)", (chat, self._dump_facts(facts)))
            self.db.execute(
                """DELETE FROM turns WHERE chat=? AND id NOT IN
                (SELECT id FROM turns WHERE chat=? ORDER BY id DESC LIMIT 200)""",
                (chat, chat),
            )

    def status(self, chat, event, value):
        with self.db:
            self.db.execute("UPDATE turns SET status=? WHERE chat=? AND event=?", (value, chat, event))

    def clear(self, chat):
        with self.db:
            self.db.execute("DELETE FROM turns WHERE chat=?", (chat,))
            self.db.execute("DELETE FROM contacts WHERE chat=?", (chat,))

    def rename(self, old_chat: str, new_chat: str) -> None:
        if not old_chat or not new_chat or old_chat == new_chat:
            return
        with self.db:
            self.db.execute("UPDATE OR IGNORE turns SET chat=? WHERE chat=?", (new_chat, old_chat))
            self.db.execute("DELETE FROM turns WHERE chat=?", (old_chat,))
            old_row = self.db.execute("SELECT facts FROM contacts WHERE chat=?", (old_chat,)).fetchone()
            if old_row:
                cur_row = self.db.execute("SELECT facts FROM contacts WHERE chat=?", (new_chat,)).fetchone()
                merged = self._load_facts(old_row[0])
                if cur_row:
                    merged.update(self._load_facts(cur_row[0]))
                self.db.execute(
                    "INSERT OR REPLACE INTO contacts VALUES(?,?)",
                    (new_chat, self._dump_facts(merged)),
                )
                self.db.execute("DELETE FROM contacts WHERE chat=?", (old_chat,))
