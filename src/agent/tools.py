"""Model-invoked tools (OpenAI-compatible function calling) for the personal agent.

Only read-only tools are registered for now. Every handler takes a JSON-decoded
dict and returns a small JSON-serialisable dict; the engine wraps calls so a bad
argument or handler exception is fed back to the model as {"error": ...} instead
of crashing the turn.

Important: handlers reuse the Agent's own Memory / knowledge rows (single SQLite
connection, same process). Do NOT import ZhihuiMCPServer here — it opens a second
connection to data/agent/mirror.db.
"""

from dataclasses import dataclass
from typing import Any, Callable

from .knowledge import MEMORY_RECALL_RE, compact, current_question, is_pure_chat, local_clock, resolve
from .memory import masked_facts, sensitive_text
from .whitelist import contact_key


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict
    handler: Callable[[dict], dict]
    write: bool = False

    def schema(self) -> dict:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


def _int(value: Any, default: int, low: int, high: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def _search_knowledge(agent):
    def run(args: dict) -> dict:
        query = str(args.get("query") or "").strip()
        if not query or len(query) > 500:
            return {"error": "query 须为 1 到 500 个字符"}
        top_k = _int(args.get("top_k"), 5, 1, 10)
        plan = resolve(agent.rows, query, [])
        titles = list(plan.titles)
        if not titles and plan.mode == "chat":
            key = current_question(query)
            scored: list[tuple[int, str]] = []
            for row in agent.rows:
                terms = [*row.get("keywords", []), row.get("title", ""), row.get("question", "")]
                score = max((len(compact(t)) for t in terms if compact(t) and compact(t) in key), default=0)
                if score:
                    scored.append((score, row["title"]))
            titles = [title for _, title in sorted(scored, key=lambda item: (-item[0], item[1]))]
        model = agent.generate
        embeddings = getattr(model, "knowledge_embeddings", None)
        if (
            not titles
            and embeddings is not None
            and plan.mode in {"chat", "consult"}
            and not is_pure_chat(query)
            and not MEMORY_RECALL_RE.search(compact(query))
            and not getattr(model.usage, "embedding_queried", False)
        ):
            model.usage.embedding_queried = True
            titles = embeddings.search(agent.rows, query, min(top_k, 3))
            model.usage.semantic_hits = titles
        by_title = {row["title"]: row for row in agent.rows}
        matches = [
            {
                "title": title,
                "question": by_title[title].get("question", ""),
                "answer": str(by_title[title].get("answer", ""))[:1500],
            }
            for title in titles[:top_k]
            if title in by_title
        ]
        return {"query": query, "total_rows": len(agent.rows), "matches": matches}

    return run


def _get_contact_memory(agent, chat: str):
    def run(args: dict) -> dict:
        target = str(args.get("chat") or chat).strip() or chat
        if contact_key(target) != contact_key(chat):
            return {"error": "只能查询当前联系人的记忆"}
        limit = _int(args.get("limit"), 5, 1, 20)
        facts, turns = agent.memory.context(chat, limit)
        return {
            "chat": chat,
            "facts": masked_facts(facts),
            "turns": [
                {"question": q, "answer": a}
                for q, a in turns if not sensitive_text(q) and not sensitive_text(a)
            ],
        }

    return run


def _get_runtime_status(agent):
    def run(args: dict) -> dict:
        return {
            "provider": agent.cfg.provider,
            "model": agent.cfg.model,
            "knowledge_count": len(agent.rows),
            "allow_send": bool(agent.cfg.allow_send),
            "history_limit": agent.cfg.history,
        }

    return run


def build_tools(agent, *, chat: str, include_admin: bool = False) -> dict[str, ToolSpec]:
    """Build tools for the current contact. Runtime status is reserved for admin clients."""
    specs = [
        ToolSpec(
            name="search_knowledge",
            description="查询内部知识库（课程、价格、时间、地址等资料条目）。当【资料】中没有直接依据、或需要核对业务事实时调用。",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "要检索的独立问题或关键词，如「手捏陶多少钱」"},
                    "top_k": {"type": "integer", "description": "最多返回几条，默认 5，最大 10"},
                },
                "required": ["query"],
            },
            handler=_search_knowledge(agent),
        ),
        ToolSpec(
            name="get_contact_memory",
            description="查询当前联系人的长期记忆（称呼、偏好、备注）和最近几轮对话。",
            parameters={
                "type": "object",
                "properties": {
                    "limit": {"type": "integer", "description": "最近对话条数，默认 5，最大 20"},
                },
            },
            handler=_get_contact_memory(agent, chat),
        ),
        ToolSpec(
            name="get_current_time",
            description="读取运行本助手的设备当前日期、星期、本地时间和 UTC 偏移，仅用于查询当前时间。",
            parameters={"type": "object", "properties": {}},
            handler=lambda args: local_clock(),
        ),
    ]
    if include_admin:
        specs.append(
            ToolSpec(
                name="get_runtime_status",
                description="查询本助手当前的运行状态（模型、知识库条数）。仅限管理员或受控 MCP 客户端。",
                parameters={"type": "object", "properties": {}},
                handler=_get_runtime_status(agent),
            )
        )
    return {spec.name: spec for spec in specs}
