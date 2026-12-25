# 知回 · MCP 服务接入指南（供外部 AI 工具调用）

知回内置标准 **Model Context Protocol (MCP)** 服务（`src/agent/mcp_server.py`，兼容 `2025-06-18` / `2025-03-26` / `2024-11-05` JSON-RPC 2.0 协议，零额外第三方依赖），支持 **stdio**（推荐，本机进程通信）与 **Streamable HTTP**（仅绑定 `127.0.0.1` + 可选 Bearer 鉴权）两种传输方式。

Claude Desktop、Cursor、Antigravity、Windsurf 及任意自研 AI Agent 均可直接接入，调用知回的白名单治理、知识库检索与导入、联系人长短期记忆、拟人化回复生成、只读真机感知与受控发送能力。

---

## 1. 快速接入配置

### 方式 A：stdio 模式（推荐，零端口暴露）

将以下配置添加到 Claude Desktop / Cursor / Antigravity 的 MCP 配置文件（将 `/path/to/wechat` 替换为本仓库实际路径）：

```json
{
  "mcpServers": {
    "zhihui-wechat": {
      "command": "/path/to/wechat/.venv/bin/python",
      "args": [
        "/path/to/wechat/run_agent.py",
        "mcp",
        "--llm",
        "--provider",
        "minimax"
      ]
    }
  }
}
```

- 不调用云端模型时去掉 `--llm --provider minimax` 即可离线运行（规则检索 + 白名单/记忆/知识库管理全可用）。
- 如需让 `send_wechat_reply` 在 `dry_run=false` 时具备真实发送能力，需在 `args` 中显式追加 `"--allow-send"` 并开启 macOS 控制权限（macOS 27+：`系统与App保护覆盖`；macOS 14–26：`辅助功能`）。
- 若同时运行着真机镜像服务（如 `run_agent.py mirror --port 8770`），可追加 `"--mirror-url", "http://127.0.0.1:8770"` 让 `read_active_wechat_chat` 直接复用镜像状态，避免重复截图。

### 方式 B：Streamable HTTP 模式（跨进程 / 自定义 Agent 调用）

```sh
AGENT_MCP_TOKEN="your-local-secret" \
  .venv/bin/python run_agent.py mcp --transport http --port 8771 --llm --provider minimax
```

- 健康检查：`GET http://127.0.0.1:8771/health`
- JSON-RPC 端点：`POST http://127.0.0.1:8771/mcp`（配置了 `AGENT_MCP_TOKEN` 时需带请求头 `Authorization: Bearer your-local-secret`）

---

## 2. 暴露的 10 个 Tools（输入 / 输出规范）

| Tool | 安全级别 | 输入参数（JSON） | 输出结构（JSON） |
| --- | --- | --- | --- |
| `generate_reply` | 只读预览（默认） | `{"chat": "林晓", "text": "那我们俩呢？", "kind": "text", "save_memory": false}` | `{"status", "intent", "reply", "mode", "sources", "query", "facts", "turns", "calls", "tokens", "verbatim", "saved_memory"}` |
| `read_active_wechat_chat` | 只读 | `{"limit": 20}` | `{"ok", "source": "mirror\|capture", "active_chat", "is_group", "whitelisted", "messages": [...], "sidebar": [...]}` |
| `send_wechat_reply` | 受控发送（默认 `dry_run=true`） | `{"chat": "林晓", "text": "好的，周六见", "dry_run": true}` | `{"status": "dry_run\|pending\|blocked\|failed", "chat", "text", "reason\|error"}` |
| `list_whitelist` | 只读 | `{}` | `{"contacts": [...], "candidates": [{"name", "preview", "seen"}]}` |
| `update_whitelist` | 本地写（热生效） | `{"action": "add\|remove", "name": "王五"}` | `{"ok", "action", "name", "changed", "contacts": [...], "candidates": [...]}` |
| `search_knowledge` | 只读 | `{"query": "拉坯课多少钱", "top_k": 5}` | `{"query", "total_rows", "matches": [{"title", "question", "keywords", "answer", "unit_price?", "verbatim?"}]}` |
| `import_knowledge` | 本地写（热生效） | `{"mode": "append\|replace", "raw_text": "...", "file_path": "", "rows": [], "use_llm": true}` | `{"ok", "mode", "added", "updated", "total", "engine", "calls", "tokens", "saved_to", "titles": [...]}` |
| `get_contact_memory` | 只读 | `{"chat": "林晓", "limit": 10}` | `{"chat", "facts": {"称呼": "..."}, "turns": [{"question", "answer", "confirmed"}]}` |
| `clear_contact_memory` | 本地清除 | `{"chat": "林晓"}` | `{"ok": true, "chat": "林晓"}` |
| `get_runtime_status` | 只读 | `{}` | `{"server", "version", "provider", "model", "cloud", "allow_send", "knowledge_count", "whitelist_count", "macos_version", "wechat_version", "screen_permission", "control_permission"}` |

---

## 3. 暴露的 4 个只读 Resources

| URI / 模板 | 说明 |
| --- | --- |
| `zhihui://status` | 服务运行状态、当前模型、知识库/白名单统计与 macOS 权限状态 |
| `zhihui://whitelist` | 实时生效的私聊白名单与待放行陌生私聊列表 |
| `zhihui://knowledge` | 当前生效的全部标准知识库条目 JSON |
| `zhihui://contacts/{chat}/memory` | 指定联系人的长期偏好与最近对话（支持 URL 编码的中文备注名） |

---

## 4. 安全与状态同步保证

1. **零重启热联动**：`update_whitelist` 直接写入带 `fcntl` 文件锁的 `data/agent/whitelist.json`，运行中的 `watch` 与 `mirror` 进程自动热重载生效；`import_knowledge` 默认写入 `AGENT_KNOWLEDGE` 或 `private/knowledge.json`，绝不覆盖仓库自带的 `config/agent_demo.json`。
2. **记忆零污染预览**：`generate_reply` 默认 `save_memory=false`，在隔离内存快照上推理，不污染该联系人的 SQLite 记忆；只有显式传 `save_memory=true` 才落库。
3. **三道发送熔断**：`send_wechat_reply` 默认 `dry_run=true`；即便外部 AI 传入 `dry_run=false`，仍必须同时满足：① 启动参数含 `--allow-send`（或 `AGENT_ALLOW_SEND=1`）；② 目标在私聊白名单内且非群聊/系统号、内容通过垃圾词/敏感词校验；③ 通过 macOS 控制权限检测并经 `PrivateSender` 二次确认前台微信标题与空草稿保护。
