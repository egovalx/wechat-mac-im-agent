"""Configuration shared by the CLI, RPA adapter and the local demo."""

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import dotenv_values, load_dotenv

from .providers import select_provider

ROOT = Path(__file__).resolve().parents[2]
DEMO_CONTACTS = ("林晓", "陈屿", "陌生访客")
DEFAULT_HANDOFF_REPLY = "这个我得再确认一下，免得给你说错了。"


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
    provider: str = "auto"
    handoff_reply: str = DEFAULT_HANDOFF_REPLY
    embedding_model: str = ""
    embedding_key: str = field(default="", repr=False)
    embedding_min_score: float = 0.70

    @classmethod
    def load(cls, demo=False, *, isolated=False):
        if not isolated:
            load_dotenv(ROOT / ".env", override=False)
        defaults = dotenv_values(ROOT / ".env.example", interpolate=False)
        env = defaults if isolated else {**defaults, **os.environ}

        def items(name):
            return tuple(x.strip() for x in env[name].replace("，", ",").split(",") if x.strip())

        def path(name):
            return ROOT / env[name] if env[name] else None

        def integer(name, low, high):
            value = int(env[name])
            if not low <= value <= high:
                raise ValueError(f"{name} 应在 {low} 到 {high} 之间")
            return value

        provider, url, model, key, tokens = select_provider(env)
        if not 32 <= tokens <= 8192:
            raise ValueError("AGENT_MAX_TOKENS 或供应商的 MAX_TOKENS 应在 32 到 8192 之间")
        interval = float(env["AGENT_POLL_SECONDS"])
        if not 1 <= interval <= 300:
            raise ValueError("AGENT_POLL_SECONDS 应在 1 到 300 之间")
        embedding_enabled = not isolated and env.get("AGENT_EMBEDDING_ENABLED", "1") == "1"
        embedding_score = float(env.get("AGENT_EMBEDDING_MIN_SCORE", "0.70")) if embedding_enabled else 0.70
        if not 0 < embedding_score <= 1:
            raise ValueError("AGENT_EMBEDDING_MIN_SCORE 应在 0 到 1 之间且大于 0")
        return cls(
            contacts=frozenset(DEMO_CONTACTS[:2] if demo else items("AGENT_CONTACTS")),
            spam=items("AGENT_SPAM_WORDS"),
            key=key,
            endpoint=url,
            model=model,
            provider=provider,
            max_tokens=tokens,
            timeout=integer("AGENT_TIMEOUT", 1, 120),
            history=integer("AGENT_HISTORY_TURNS", 1, 30),
            interval=interval,
            allow_send=not demo and env["AGENT_ALLOW_SEND"] == "1",
            knowledge=ROOT / "config/agent_demo.json" if demo else path("AGENT_KNOWLEDGE"),
            layout=path("AGENT_LAYOUT"),
            persona=env["AGENT_PERSONA"],
            ocr_model=env["AGENT_OCR_MODEL"],
            ocr_tokens=integer("AGENT_OCR_MAX_TOKENS", 512, 16384),
            handoff_reply=env.get("AGENT_HANDOFF_REPLY", DEFAULT_HANDOFF_REPLY).strip(),
            embedding_model=env.get("AGENT_EMBEDDING_MODEL", "").strip() if embedding_enabled else "",
            embedding_key=(env.get("DASHSCOPE_API_KEY", "").strip() or env.get("QWEN_API_KEY", "").strip()) if embedding_enabled else "",
            embedding_min_score=embedding_score,
        )
