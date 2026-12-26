# 知回 · 个人微信自动回复 AI Agent 技术架构文档

## 1. 架构总览与设计原则

**知回**（入口 `run_agent.py`）是一个面向 macOS 个人微信私聊的自动化回复 AI Agent。它在复用上游 `wechat-mac-rpa` 窗口感知、会话列表点击与系统自动化基础能力的同时，独立构建了完整的**消息路由、两阶段知识库检索、长短期记忆、安全发送状态机**以及**1:1 隔离模拟微信测试体系**。

核心设计原则：

- **三面同核**：真实微信桌面模式（`watch`）、**真机镜像模拟模式（`mirror`，默认只读抓取真实微信、所有回复仅落在 1:1 模拟机、零操作零风控；亦可在控制台界面内一键热切换为「真机自动回复」，无需改 `.env` 或重启）** 与纯本地隔离模拟微信（`sim`）共用同一套 `Monitor → Agent → Knowledge → Memory` 核心链路。
- **默认保守（Fail-Closed）**：每次启动默认只读/草稿不发送；命令行真机发送需双重显式开关（`AGENT_ALLOW_SEND=1` + `--send`），镜像控制台内开启真机发送需显式弹窗确认并通过 macOS 控制权限检测，且重启后自动恢复安全镜像；任何标题歧义、草稿残留、窗口切换、新消息插队或数值幻觉均直接中止发送。
- **配置与密钥解耦**：所有 API Key、模型名、Token 上限、垃圾词、知识库路径与布局参数均通过 `.env` 或环境变量注入，源码零硬编码；白名单（`data/agent/whitelist.json`）与知识库（控制台「导入资料」）支持**零重启热更新**；各云端供应商严格绑定各自官方 Endpoint 与专属密钥，无跨供应商回退。
- **精准防「答非所问」与抗 OCR 抖动**：云端采用「先检索改写、再基于命中原文生成」的两阶段模式，统一开启原生 JSON 模式（含 MiniMax `json_object`）与格式纠偏单次重试，辅以本地精确算账、原文保真（`verbatim`）、数值单位核验、窗口尺寸自适应（`AdaptiveLayoutParser`）与联系人/气泡 OCR 抖动归一化。

---

## 2. 系统分层架构图

```mermaid
flowchart TD
    subgraph Entry["入口层 (CLI / 原生启动器 / 外部 AI 客户端)"]
        CLI["run_agent.py\n(mcp / mirror / watch / sim / import / allow / deny / contacts / web / demo / doctor)"]
        CMD["启动模拟微信 / 启动云端模拟微信 / 启动真机镜像模拟 (.command)"]
        SWIFT["scripts/simulator.swift\n(macOS AppKit + WKWebView 双窗口, 支持最小化恢复)"]
        EXTAI["外部 AI 工具\n(Claude Desktop / Cursor / Antigravity / 自定义 Agent)"]
    end

    subgraph Surface["四运行面适配层"]
        subgraph Live["真实 macOS 微信桌面面"]
            CAP["build_adaptive_reader + AdaptiveLayoutParser\n(任意窗口尺寸自适应 >=500×460 + 视觉 OCR)"]
            CTRL["DesktopControls\n(Quartz 窗口内点击 + AppleScript)"]
            TITLE["chat_title.py\n(标题栏像素裁剪 + Vision OCR 复核)"]
        end
        subgraph Mirror["真机镜像桥接层 (默认只读, 界面可一键切真机发送)"]
            MIR["src/agent/mirror.py\nMirrorBridge (会话归并/保留模拟回复/热白名单/动态真机开关)"]
        end
        subgraph MCP["标准 MCP 服务面 (stdio / 127.0.0.1 Streamable HTTP)"]
            MCPSRV["src/agent/mcp_server.py\nZhihuiMCPServer (JSON-RPC 2.0 · 10 Tools + 4 Resources)"]
        end
        subgraph Sim["隔离模拟微信测试面 (127.0.0.1)"]
            SIMSRV["src/agent/simulator.py\n(FastAPI + /pair + /session + /knowledge/* + /contacts/* + /mirror/*)"]
            SIMUI["src/agent/sim/*\n(1:1 Mac 微信 4.x UI + 控制台 + 导入资料 + 模式切换)"]
            TAB["TabControls + TabSender\n(内存剪贴板 + DOM 隔离操作)"]
        end
    end

    subgraph Core["核心编排与状态机层"]
        MON["src/agent/monitor.py\nMonitor (标准名归一化/抗抖动增量对齐/未读切换/发前复核/发送确认)"]
        SND["src/agent/sender.py\nPrivateSender (contact_key 标题校验/草稿保护/禁止误清)"]
        WL["src/agent/whitelist.py + whitelist_ui.py\nWhitelistStore (原子文件锁 + mtime 热重载 + 候选放行)"]
    end

    subgraph Brain["决策、知识与记忆层"]
        ENG["src/agent/engine.py\nAgent + LanguageModel (JSON 模式 + 单次纠偏重试) / offline"]
        KB["src/agent/knowledge.py + ingest.py\n规则检索、数值核验与 Word/PDF/文本分块导入"]
        SEM["src/agent/embeddings.py\n后台更新索引与 NumPy 余弦相似度"]
        MEM["src/agent/memory.py\nMemory (SQLite 按会话隔离近况 + 长期偏好 + rename 迁移)"]
        PROV["src/agent/providers.py\n多供应商路由 (qwen/deepseek/minimax/glm/kimi/custom)"]
        CFG["src/agent/settings.py\nSettings (.env 配置加载与校验)"]
    end

    subgraph Data["数据与外部服务"]
        JSON["config/agent_demo.json 或 AGENT_KNOWLEDGE"]
        WLJSON["data/agent/whitelist.json"]
        DB["data/agent/mirror.db | preview.db | live.db | :memory:"]
        LLM["OpenAI 兼容云端大模型 API"]
        VDB["SQLite 向量缓存"]
        EMB["百炼 text-embedding-v4"]
    end

    CMD --> CLI
    CLI --> SWIFT
    SWIFT --> SIMSRV
    CLI --> Live
    CLI --> Mirror
    CLI --> MCPSRV
    CLI --> SIMSRV
    EXTAI <--> MCPSRV
    CAP --> MIR
    CAP --> MCPSRV
    MIR <--> SIMSRV
    SIMSRV <--> SIMUI
    SIMSRV --> TAB

    CAP --> MON
    MIR --> MON
    TAB --> MON
    MON --> ENG
    MON --> SND
    MON --> WL
    MIR --> WL
    MCPSRV --> ENG
    MCPSRV --> SND
    MCPSRV --> WL
    MCPSRV --> KB
    MCPSRV --> MEM
    SND --> CTRL
    SND --> TAB
    CTRL --> TITLE

    ENG --> KB
    ENG --> MEM
    ENG --> PROV
    ENG --> CFG
    KB --> JSON
    KB -->|读取及更新知识条目| SEM
    SEM --> VDB
    SEM --> EMB
    WL --> WLJSON
    MEM --> DB
    PROV --> LLM
```

---

## 3. 核心模块职责与代码映射

| 层次 | 模块路径 | 核心职责 |
| --- | --- | --- |
| **CLI 入口** | `run_agent.py` | 统一提供 `mcp`（标准 MCP 服务，stdio / Streamable HTTP）、`mirror`（真机镜像 + 界面内动态切真机发送）、`watch`（真机监听，支持 `--send`/`--switch`/`--ui`/`--provider`）、`sim`（双窗口模拟微信）、`import`（文档批量入库）、`allow`/`deny`/`contacts`（零重启白名单）、`web`/`demo`/`doctor`/`forget` |
| **MCP 服务层** | `src/agent/mcp_server.py` | 实现零额外依赖的标准 MCP JSON-RPC 2.0 服务（兼容 `2025-06-18` / `2025-03-26` / `2024-11-05`），对外提供 10 个 Tools 与 4 个只读 Resources，供 Claude Desktop / Cursor / Antigravity 等外部 AI 工具安全调用，详见 [MCP 接入指南](mcp.md) |
| **配置与供应商** | `src/agent/settings.py`<br>`src/agent/providers.py` | 读取 `.env` 与 `.env.example` 默认值，校验范围与白名单；按 `AGENT_PROVIDER` 隔离路由至通义千问、DeepSeek、MiniMax（原生开启 `response_format: json_object`）、智谱 GLM、Kimi 或自定义兼容端点 |
| **真机桌面适配** | `src/agent/desktop.py`<br>`src/action/chat_title.py` | 封装 macOS 权限检查（兼容 macOS 27 `录屏与系统录音`/`系统与App保护覆盖` 与旧版 `屏幕录制`/`辅助功能`）、`AdaptiveLayoutParser` 实时分割线检测与 `500×460` 紧凑窗口适配、文件锁（`watch.lock`）、临时截图清理、`VisionClient` 及 Quartz 点击 |
| **真机镜像桥接** | `src/agent/mirror.py` | 默认以只读零风控模式将真实微信同步至模拟机并保留历史模拟回复气泡；提供 `set_live_send()` 在控制台界面内热切换「安全镜像 ↔ 真机自动回复」与「自动切换未读」，`_rekey_chat_locked()` 防 OCR 昵称分裂，`_agent_lock` 分离网络调用与界面轮询 |
| **动态热白名单** | `src/agent/whitelist.py`<br>`src/agent/whitelist_ui.py` | 基于 `fcntl` 文件锁与原子替换持久化 `data/agent/whitelist.json`，纳秒 `mtime` 零重启热重载；`contact_key()` 归一化连字符/中点/Emoji/中文空格 OCR 抖动；自动记录待放行私聊并支持一键放行 |
| **会话状态机** | `src/agent/monitor.py` | 按白名单标准名管理每会话基线与抗抖动增量对齐（`appended()` 支持全半角标点归一化与尾锚点容错，同时拦截空帧和上翻历史），合并连续来信，检测侧栏新增未读并切换，发送前二次复核（`stale`）与本人新气泡确认（`pending → confirmed`） |
| **保守发送器** | `src/agent/sender.py` | 继承上游 `WeChatMessageSender`，强化三项安全策略：粘贴/回车前使用 `contact_key()` 校验私聊标题并拦截群聊；聚焦输入框后先校验是否已有手写草稿，有则立即中止；内容不一致时拒绝自动清空重试 |
| **决策引擎** | `src/agent/engine.py` | 前置拦截（白名单、非文本附件、超长/空白、垃圾词、验证码/转账/密钥、重复事件 ID）；调度时钟查询、知识检索、模型生成（含 `<think>` 清洗、JSON 格式纠偏单次重试）、原文保真与数值/越权护栏 |
| **知识库与导入** | `src/agent/knowledge.py`<br>`src/agent/ingest.py`<br>`config/agent_demo.json` | 校验并加载 JSON 知识库。支持 Word、带文字层的 PDF、文本、Markdown 和粘贴导入，保留章节、问答与表格边界。处理否定前提、多课程隔离与本地核算。 |
| **向量召回** | `src/agent/embeddings.py`<br>`src/agent/tools.py` | 云端模式有百炼密钥时，启动和更新知识库后后台补齐 SQLite 向量缓存。关键词查不到时按条件补召回，结果进入原有证据校验。 |
| **长短期记忆** | `src/agent/memory.py` | 基于 SQLite 按 `chat` 严格隔离存储（`mirror.db` / `preview.db` / `live.db` / `:memory:`）：保留最近 200 轮记录，仅 `demo`/`confirmed` 作为已答历史；提供 `rename()` 在 OCR 昵称归并时无损迁移多轮记忆与长期偏好 |
| **隔离模拟器** | `src/agent/simulator.py`<br>`src/agent/native.py`<br>`src/agent/sim/*`<br>`scripts/simulator.swift` | 仅绑定 `127.0.0.1` 的 FastAPI + WebSocket 服务，提供双窗口桥接、知识库可视化上传/管理（`/knowledge/*`）、白名单热操作（`/contacts/*`）与镜像/真机切换（`/mirror/*`）；前端 1:1 复刻 Mac 微信 4.x 浅色/深色界面，支持最小化后点 Dock 或 `⌘1`/`⌘2` 恢复 |

---

## 4. 端到端消息处理与发送确认时序

```mermaid
sequenceDiagram
    participant UI as 微信窗口 / 模拟微信
    participant Mon as Monitor
    participant Ag as Agent & Knowledge
    participant Mem as SQLite Memory
    participant LLM as 云端模型 (可选)
    participant Snd as PrivateSender

    UI->>Mon: 1. 感知帧 (标题 / 侧栏未读 / 可见气泡)
    Mon->>Mon: 2. 校验私聊白名单与非歧义标题
    Mon->>Mon: 3. 与上次基线对齐，提取连续新增对方消息
    Mon->>Ag: 4. 构造 Event(sha256_tail_id, chat, text)
    Ag->>Ag: 5. 前置拦截 (垃圾词/附件/敏感词/重复ID)
    Ag->>Mem: 6. 读取当前联系人 facts 与近期已确认 history

    alt 命中系统时钟
        Ag->>Ag: 本地时钟直接返回日期/时间
    else 命中 unavailable 或无关域外词
        Ag->>Ag: 本地拦截，返回对应缺失确认话术 (0 次模型调用)
    else 云端两阶段检索 + 生成
        Ag->>LLM: 7a. Plan 阶段 (来信 + 历史 + 资料目录)
        LLM-->>Ag: 返回 {query, mode, titles[<=3]} 并校验合法性
        Ag->>Ag: 7b. 本地算账 estimate() + 判断 verbatim
        opt 非 verbatim 且 mode == answer/chat
            Ag->>LLM: 7c. Generate 阶段 (独立问题 + 命中原文 + 核算)
            LLM-->>Ag: 返回 {intent, reply}
            Ag->>Ag: 7d. 数值单位核验 measurements() & 越权承诺拦截
        end
    end

    Ag->>Mem: 8. 写入 turns(status=draft/review) 与 facts
    Ag-->>Mon: 返回 Decision

    opt 开启发送且 status == draft
        Mon->>UI: 9. 刷新二次复核帧 (recheck)
        alt 窗口切换或消息变化
            Mon->>Mem: 标记 status=stale，取消发送
        else 画面一致
            Mon->>Mem: 标记 status=pending
            Mon->>Snd: 10. 校验标题 + 空草稿检查 + 粘贴 + 回车
            Snd->>UI: 写入输入框并发送
            UI-->>Mon: 下一轮帧出现匹配本人新气泡 (compact 规范化比对)
            Mon->>Mem: 更新 status=confirmed
        end
    end
```

---

## 5. 知识库检索与反「答非所问」机制

为避免大模型幻觉或离线关键词误触发导致答非所问，项目采用 **四道防线**：

1. **前置范围与否定前提处理（`knowledge.py`）**：
   - `current_question()` 先剥离「我不是问……」「我工作日没空……」等否定/排除背景，避免把前提误判为提问目标。
   - 明确缺失的业务事实（实时余位、退款金额、停车位、折扣优惠、发票、具体运费、工作日排课）与明显域外问题（天气、股票、代码等）在本地直接拦截，返回对应分类的确认话术，不调用模型、不胡乱套用其他条目。
2. **两阶段受限检索（`engine.py`）**：
   - **Stage 1（Planner）**：仅将 `{title: question}` 紧凑目录与近期历史交给模型，要求输出独立改写问句 `query`、意图模式 `mode`（`answer` / `clarify` / `missing` / `chat` / `review`）以及至多 3 个严格来自目录键的 `titles`；格式或标题非法时允许自修复一次，仍无效则中止。
   - **Stage 2（Generator）**：仅将命中的原文条目与本地算账结果传入，并清空无关历史上下文（`历史: []`），防止上轮话题串入本轮回答。
   - 模型调用 `search_knowledge` 时先查关键词。符合语义召回条件且没有关键词命中时，每轮最多用百炼生成一次查询向量，匹配当前知识条目的本机向量。命中原文回填给模型并纳入事实核验。
3. **多课程隔离与本地算账（`knowledge.py`）**：
   - 知识库支持多门带 `unit_price` 与 `duration` 的课程（如手捏陶 168 元/2h、拉坯 228 元/2.5h、釉下彩绘 128 元/1.5h）。
   - 多轮追问（如「那我们三个人一共多少？」「那它要上多久？」）按最近确认的课程主题隔离算账与时长，不串台；人数解析支持中文数字、口语（「我俩」「我和朋友」「一家三口」）并排除序数词（「第二位老师」）。
4. **原文保真与数值/越权守卫（`engine.py`）**：
   - 标记 `verbatim: true` 的高敏感条目（如预约方式、烧制周期起点、作品保管与开裂补救、团建包场）在命中后直接引用审定原文，杜绝模型擅自改写时间起点或承诺「代为提交预约」。
   - 生成文本在发出前经 `measurements()` 提取金额、天数、小时、分钟、百分比、件数、年龄等数量单位，若出现资料与核算之外的未支持数值，或出现「已预约成功/已留位/已退款」等越权承诺，直接拦截转人工（`review`）。

---

## 6. 长短期记忆与数据隔离

- **按运行模式分库**：真机镜像写 `data/agent/mirror.db`，命令行真机草稿写 `data/agent/preview.db`，命令行真机实发写 `data/agent/live.db`，模拟与演示使用纯内存 `:memory:`。
- **按联系人隔离与无损归并**：`contacts(chat PRIMARY KEY, facts)` 与 `turns(id, chat, event, question, answer, status)` 均以白名单标准名 `chat` 严格分片，单联系人滚动保留最近 200 条；当白名单更新或视觉 OCR 变体统一为标准名时，通过 `Memory.rename()` 自动迁移历史轮次与已学偏好，不丢多轮上下文。
- **防未确认污染**：`Memory.context()` 查询历史时，仅将 `status IN ('demo', 'confirmed')` 的回复视为已发内容，草稿/失败/待确认轮次向模型呈现为空答复，避免模型把未发出的草稿当成既成事实。
- **显式长期偏好**：`learn()` 仅从对方主动陈述的称呼、偏好、备注中提取结构化事实，自动过滤疑问句（「记住我名字了吗」「我喜欢什么」），绝不从模型生成的回复中反向学习。

---

## 7. 隔离模拟微信与自动化验证体系

模拟器在设计上与真实桌面完全隔离：

- **网络与权限边界**：FastAPI 仅监听 `127.0.0.1`，开启 `TrustedHostMiddleware`、严格 `Content-Security-Policy` 与 WebSocket 同源 `Origin` 校验；页面无法开启云端模式或读写本地配置；`TabControls` 禁用 `capture_screen` / `send_keys` / 系统剪贴板，所有粘贴复制均在 Python 内存完成。
- **双独立窗口架构**：`scripts/simulator.swift` 通过 AppKit + `WKWebView`（非持久化存储）拉起两个独立原生窗口——左侧为 1:1 复刻 Mac 微信 4.x（浅色纯白底板与深色分层炭灰）的纯聊天窗，右侧为抓取控制台，二者通过服务端 `/pair/{role}/{room}` WebSocket 通信。
- **三层自动化验证**：
  1. **单元测试（`pytest`，109 项）**：覆盖路由拦截、多供应商隔离与 JSON 纠偏重试、多课程算账、OCR 昵称/标点/单气泡抖动容错、热白名单、云端文档知识库导入、镜像回复保留、界面内真机发送开关以及 MCP stdio/HTTP 全协议。
  2. **浏览器端到端回归（`scripts/verify_simulator.py` + Playwright）**：在独立 Chromium 上下文中运行 12 项收发状态机测试（浅色/深色）、18 组 30 轮知识库问答测试、Word 上传导入与真机镜像/发送模式切换界面测试。
  3. **像素级 Apple Vision OCR 实测（`--ocr --scale 2`）**：不读取 DOM，直接对 2× Retina 模拟微信截图执行标题栏分割、红点未读检测、气泡连通域定位与 Apple Vision OCR，完整跑通 `switch → pending → confirmed` 闭环。

---

## 8. 标准 MCP 服务架构（供外部 AI 工具调用）

知回通过 `src/agent/mcp_server.py`（入口 `run_agent.py mcp`）向外暴露标准 **Model Context Protocol (MCP)** 服务，兼容 `2025-06-18` / `2025-03-26` / `2024-11-05` JSON-RPC 2.0 协议，零额外第三方依赖，供 Claude Desktop、Cursor、Antigravity、Windsurf 及自研 Agent 接入。完整客户端配置示例见 [MCP 服务接入指南](mcp.md)。

### 8.1 传输模式与状态共享

- **stdio（默认，推荐）**：`.venv/bin/python run_agent.py mcp [--llm --provider minimax]`，按行传输 UTF-8 JSON-RPC 2.0，所有日志强制走 `stderr`，零端口暴露。
- **Streamable HTTP**：`.venv/bin/python run_agent.py mcp --transport http --port 8771`，仅监听 `127.0.0.1`（`TrustedHostMiddleware`），提供 `POST /mcp` 与 `GET /health`，配置 `AGENT_MCP_TOKEN` 或 `--token` 时启用常量时间 Bearer 鉴权。
- **单源热联动**：直接读写同一份 `WhitelistStore`（`data/agent/whitelist.json`）、`Memory`（SQLite）和知识库文件（`AGENT_KNOWLEDGE` 或 `private/knowledge.json`，绝不覆写仓库自带的 `config/agent_demo.json`）；若传入 `--mirror-url`，`read_active_wechat_chat` 可直接复用运行中的真机镜像服务避免重复截图。

### 8.2 暴露的 10 个 Tools 与 4 个 Resources

| 分类 | 接口名 / URI | 输入要点 | 输出要点 |
| --- | --- | --- | --- |
| **回复与感知** | `generate_reply` | `chat`, `text`, `kind?`, `save_memory=false` | 完整决策结果（`status`/`intent`/`reply`/`mode`/`sources`/`query`/`calls`/`tokens`）；默认在内存快照推演，不污染记忆 |
| **回复与感知** | `read_active_wechat_chat` | `limit=20` | 只读返回当前会话标题、是否群聊/白名单、最近消息与侧栏摘要（自动记录白名单外候选） |
| **受控发送** | `send_wechat_reply` | `chat`, `text`, `dry_run=true` | 默认试运行仅校验不发送；真实发送须 `dry_run=false` + 启动 `--allow-send` + 白名单私聊 + macOS 控制权限 + `PrivateSender` 标题/空草稿校验 |
| **白名单热管理** | `list_whitelist` / `update_whitelist` | `action: add\|remove`, `name` | 返回最新 `contacts` 与 `candidates`，原子落盘并在运行中的 `watch`/`mirror` 热生效 |
| **知识库管理** | `search_knowledge` / `import_knowledge` | `query`/`top_k` 或 `raw_text`/`file_path`/`rows`, `mode`, `use_llm` | 检索命中条目，或解析 `.docx`/`.pdf`/`.txt`/`.md`/`.json` 和粘贴文案并合并落盘 |
| **记忆与状态** | `get_contact_memory` / `clear_contact_memory` / `get_runtime_status` | `chat`, `limit?` | 返回联系人 `facts` 与 `turns`；或清除记忆；或返回模型、知识库/白名单统计与 macOS 权限状态 |
| **只读 Resources** | `zhihui://status`、`zhihui://whitelist`、`zhihui://knowledge`、`zhihui://contacts/{chat}/memory` | 标准 `resources/read` URI（支持 URL 编码中文名） | 返回对应 JSON 文档，供外部客户端直接挂载为上下文 |

---

## 9. macOS 系统权限对照与已知边界

### 9.1 macOS 权限对照（兼容 macOS 14 – 27+）

| 能力需求 | macOS 14 – 26 入口（隐私与安全性） | macOS 27+ 入口（隐私与安全性） | 授权要点 |
| --- | --- | --- | --- |
| 只读抓取微信窗口（镜像 / 草稿） | **屏幕录制** | **录屏与系统录音** | 勾选启动程序的「终端」（或 IDE），授权后重开终端生效 |
| 真机自动发送 / 自动切换未读 | **辅助功能** + 自动化（System Events） | **系统与App保护覆盖**（非「无障碍」） | 点 `+` 添加「终端」，macOS 27 会弹出 **4 项风险确认清单**，需依次点击 4 个红色 **「好」** 后，左下角 **「允许系统与App保护覆盖」** 才会亮起可点击；测试完可随时关闭 |

### 9.2 已知边界与扩展方向

- **真机感知边界**：macOS 微信无稳定底层用户 ID，界面识别受重名备注、窗口遮挡、快速滚屏与客户端大改版影响；内置 `AdaptiveLayoutParser` 可自动适配 500×460 及以上任意窗口大小，亦可通过 `AGENT_LAYOUT` 自定义固定布局参数。
- **多模态扩展**：当前自动回复限定文本消息，语音/文件/图片占位符在前置阶段拦截；扩展方案见 [验收与扩展说明](agent-acceptance.md)（本地转写语音、隔离解析受支持文档、图片敏感信息脱敏后按需 OCR，均复用现有 `Event`、去重与审核链路）。
