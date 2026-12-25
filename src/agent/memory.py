"""Bounded per-chat history and explicit, durable preferences."""

import json
import re
import sqlite3
from pathlib import Path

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

    def seen(self, chat, event):
        return self.db.execute("SELECT 1 FROM turns WHERE chat=? AND event=?", (chat, event)).fetchone() is not None

    def context(self, chat, limit):
        row = self.db.execute("SELECT facts FROM contacts WHERE chat=?", (chat,)).fetchone()
        turns = self.db.execute(
            """SELECT question, CASE WHEN status IN ('demo','confirmed') THEN answer ELSE '' END
               FROM turns WHERE chat=? ORDER BY id DESC LIMIT ?""",
            (chat, limit),
        ).fetchall()
        return (json.loads(row[0]) if row else {}), turns[::-1]

    def record(self, chat, event, text, answer, status, facts):
        with self.db:
            self.db.execute(
                "INSERT INTO turns(chat,event,question,answer,status) VALUES(?,?,?,?,?)",
                (chat, event, text, answer, status),
            )
            self.db.execute(
                "INSERT OR REPLACE INTO contacts VALUES(?,?)", (chat, json.dumps(facts, ensure_ascii=False))
            )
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
                merged = json.loads(old_row[0])
                if cur_row:
                    merged.update(json.loads(cur_row[0]))
                self.db.execute(
                    "INSERT OR REPLACE INTO contacts VALUES(?,?)",
                    (new_chat, json.dumps(merged, ensure_ascii=False)),
                )
                self.db.execute("DELETE FROM contacts WHERE chat=?", (old_chat,))
