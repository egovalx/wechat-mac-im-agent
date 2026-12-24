"""Configuration shared by the CLI, RPA adapter and the local demo."""

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import dotenv_values, load_dotenv

ROOT = Path(__file__).resolve().parents[2]
DEMO_CONTACTS = ("林晓", "陈屿", "陌生访客")


@dataclass(frozen=True)
class Settings:
    contacts: frozenset[str]
    spam: tuple[str, ...]
    key: str = field(repr=False)
    endpoint: str
    model: str
    max_tokens: int
    timeout: int
    history: int
    interval: float
    allow_send: bool
    knowledge: Path | None
    layout: Path | None
    persona: str
    ocr_model: str
    ocr_tokens: int

    @classmethod
    def load(cls, demo=False):
        load_dotenv(ROOT / ".env", override=False)
        defaults = dotenv_values(ROOT / ".env.example", interpolate=False)
        env = {**defaults, **os.environ}

        def items(name):
            return tuple(x.strip() for x in env[name].replace("，", ",").split(",") if x.strip())

        def path(name):
            return ROOT / env[name] if env[name] else None

        def integer(name, low, high):
            value = int(env[name])
            if not low <= value <= high:
                raise ValueError(f"{name} 应在 {low} 到 {high} 之间")
            return value

        url = env["AGENT_BASE_URL"].strip().rstrip("/")
        key = env["AGENT_API_KEY"].strip()
        if url == defaults["AGENT_BASE_URL"] and env["DASHSCOPE_BASE_URL"].rstrip("/") == url:
            key = key or env.get("DASHSCOPE_API_KEY", "").strip()
        interval = float(env["AGENT_POLL_SECONDS"])
        if not 1 <= interval <= 300:
            raise ValueError("AGENT_POLL_SECONDS 应在 1 到 300 之间")
        return cls(
            contacts=frozenset(DEMO_CONTACTS[:2] if demo else items("AGENT_CONTACTS")),
            spam=items("AGENT_SPAM_WORDS"),
            key=key,
            endpoint=url,
            model=env["AGENT_MODEL"],
            max_tokens=integer("AGENT_MAX_TOKENS", 32, 8192),
            timeout=integer("AGENT_TIMEOUT", 1, 120),
            history=integer("AGENT_HISTORY_TURNS", 1, 30),
            interval=interval,
            allow_send=not demo and env["AGENT_ALLOW_SEND"] == "1",
            knowledge=ROOT / "config/agent_demo.json" if demo else path("AGENT_KNOWLEDGE"),
            layout=path("AGENT_LAYOUT"),
            persona=env["AGENT_PERSONA"],
            ocr_model=env["AGENT_OCR_MODEL"],
            ocr_tokens=integer("AGENT_OCR_MAX_TOKENS", 512, 16384),
        )
