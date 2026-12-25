# 知回 · macOS 个人微信自动回复助手

知回面向个人微信私聊。它复用 [WeChat Mac RPA](https://github.com/wq19901103wq/wechat-mac-rpa/tree/22ae61a) 的窗口识别、会话切换与文本发送模块，按联系人过滤新消息，结合对话记忆和本地资料生成回复。新入口是 `run_agent.py`，可独立使用，无需配置 Digital Human 实例。

**先试双窗口**　安装依赖后，双击 [启动模拟微信.command](启动模拟微信.command) 离线体验，或在 `.env` 配置模型密钥（默认通义千问 Qwen，也支持 `AGENT_PROVIDER=minimax/deepseek/glm/kimi/custom`）后双击 [启动云端模拟微信.command](启动云端模拟微信.command)。如需连接真实 Mac 微信，双击 **[启动真机镜像模拟.command](启动真机镜像模拟.command)**（自动跟随 `.env` 中的 `AGENT_PROVIDER`，也可用命令行 `.venv/bin/python run_agent.py mirror --windows --llm --provider qwen` 指定）：默认以**「安全镜像（仅模拟机，零风控）」**启动——只读抓取真实微信消息同步到 1:1 模拟微信中，所有 AI 回复仅落在模拟窗口；验证满意后，可**直接在镜像控制台顶部一键切换为「真机自动回复」**（无需改 `.env` 或重启，随时可一键切回安全镜像）。模拟微信（1:1 复刻 Mac 微信 4.x 浅色/深色外观）和抓取控制台是两个独立的 Mac 窗口，支持按 ⌘1 / ⌘2 唤出或恢复最小化窗口，按 ⌘3 只看聊天。在「知识库」页签点「测知识库」可复测 22 条示例知识库下的 **18 组共 30 轮**合成对话（覆盖多课程隔离、指代消解、否定前提、原文保真与反答非所问）。详细用法、各家模型配置和验证步骤见 [模拟器说明](docs/simulator.md) 与 [技术架构文档](docs/agent-architecture.md)。交付目录包含 [云端逐轮问答](deliverables/kb-review.md)、[新版 1:1 聊天演示](deliverables/sim.mp4) 与 [浅色](deliverables/sim-window.png) / [深色](deliverables/sim-dark-window.png) 实测截图。

> 根目录各启动脚本说明：`启动模拟微信.command`（离线模拟）、`启动云端模拟微信.command`（云端模拟）、`启动真机镜像模拟.command`（连接真机微信，界面内可切换安全镜像 / 真机自动回复）；`切换微信版本.command` 为原上游仓库 `run_bot.py` 遗留的历史快照脚本，与知回（`run_agent.py`）无关。

## 1　安装与试用

建议在 macOS 上使用 Python 3.11 和 Git。在解压后的目录或仓库根目录执行以下命令。已有虚拟环境时可跳过创建步骤。

```sh
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements-agent.txt
cp -n .env.example .env
chmod 600 .env
.venv/bin/python run_agent.py sim --windows
```

也可运行 `.venv/bin/python run_agent.py web`，打开 [本机调试台](http://127.0.0.1:8765)，按 Ctrl+C 停止。端口被占用时可传 `--port 8766`。离线模式使用规则回复，无需 Key。调试台只绑定本机，所有标签页共享演示会话，重启服务会清空。调试台没有操作微信的接口。

MiniMax 读取 `MINIMAX_API_KEY` 或 `MINIMAX_KEY`。使用默认的通义千问时，在 `.env` 填写百炼的 `DASHSCOPE_API_KEY`，或单独填写回复模型的 `AGENT_API_KEY`。已经配置环境变量 `QWEN_API_KEY` 时，可在 `.env` 写入 `DASHSCOPE_API_KEY=${QWEN_API_KEY}`，避免复制密钥。命令行环境变量优先。以下命令会产生模型用量。

```sh
.venv/bin/python run_agent.py sim --windows --llm --provider minimax
.venv/bin/python run_agent.py demo --llm
.venv/bin/python run_agent.py web --llm
```

交付目录中的 [操作视频](deliverables/agent-demo.mp4) 记录了真实模型处理合成会话的过程，演示中没有接入个人微信。完整测试步骤见 [验收记录](docs/agent-acceptance.md)。

## 2　连接微信

**先确认数据范围。** `watch` 使用上游截图流程。窗口截图会提交至配置的视觉模型，可能包含侧栏联系人、预览以及非白名单会话。白名单在识别后生效，限制回复模型、记忆和发送范围。即使只看草稿或执行单帧检查，也会调用云端识别。建议先使用专门的测试账号和无敏感内容的会话。请确认有权处理相关内容。

1. 登录 Mac 微信，打开一个私聊，保持桌面解锁、窗口可见，停留在消息列表底部。程序内置窗口自适应分割（`AdaptiveLayoutParser`），支持任意拖动调整 Mac 微信窗口尺寸（最低支持至 500 × 460 逻辑点，无需手动固定宽高）。
2. 在「系统设置 → 隐私与安全性」为实际启动程序的**终端**（或 IDE）开启所需权限（授权后如未立即生效，按 ⌘Q 退出并重启终端）：
   - **只读镜像 / 草稿模式（必需）**：开启 **「屏幕录制」**（macOS 27+ 名称为 **「录屏与系统录音」**）。
   - **真机自动回复 / 切换未读（开启发送时才需要）**：
     - **macOS 27 及以上**：进入 **「系统设置 → 隐私与安全性 → 系统与App保护覆盖」**（注意：不要选旁边仅面向屏幕朗读器的「无障碍」），点击 `+` 添加 **终端**（`/System/Applications/Utilities/终端.app`），在弹出的风险确认框中**依次点击 4 行右侧的红色「好」**，待左下角 **「允许系统与App保护覆盖」** 亮起后点击并验证指纹/密码。
     - **macOS 14 – 26**：进入 **「系统设置 → 隐私与安全性 → 辅助功能」**，勾选 **终端**，并按系统提示允许控制 System Events。
   - 新入口通过系统 Quartz 点击，无需另装 cliclick。
3. **方式 A（推荐 · 图形界面一键切换，无需改 `.env`）**：双击 [启动真机镜像模拟.command](启动真机镜像模拟.command)，先在「安全镜像（仅模拟机）」下核对白名单与回复效果；确认无误后点击控制台顶部 **「真机自动回复」** 即可切换为直接发往真机微信（并可按需勾选「自动切换白名单未读」），随时可一键切回安全镜像；下次启动默认回到安全镜像。
4. **方式 B（命令行模式）**：设置 `.env` 中的 `DASHSCOPE_API_KEY` 和 `AGENT_CONTACTS`（或使用下方的零重启热白名单），先执行检查与草稿监听（可通过 `--provider` 直接指定模型供应商，无需改 `.env`）：

```sh
.venv/bin/python run_agent.py doctor
.venv/bin/python run_agent.py watch --once
.venv/bin/python run_agent.py watch --ui --provider minimax
```

**白名单零重启热管理**　真机运行 `mirror` 或 `watch` 时无需改 `.env` 或重启进程：启动时加 `--ui`（或在另一终端运行 `.venv/bin/python run_agent.py contacts`）会打开本机白名单热管理页 `http://127.0.0.1:8769`，有白名单外陌生人发来私聊会自动出现在「待放行」列表，点「+ 立即加入白名单」即刻生效；白名单与会话匹配会自动归一化视觉 OCR 的连字符（`-`/`--`/`—`）、中点、Emoji 与中文空格抖动，避免重复联系人或刷丢聊天记录。也可直接用命令实时放行/移出：

```sh
.venv/bin/python run_agent.py allow "新客户备注名"
.venv/bin/python run_agent.py deny "新客户备注名"
.venv/bin/python run_agent.py allow
```

默认监听当前会话，每次轮询完成后等待 3 秒。首帧仅用于识别已有消息。请在出现「微信窗口读取成功」后，从测试账号发一条新消息。可选的 `watch --switch` 会点击侧栏中白名单联系人的新增未读并改变已读状态。请将测试会话置顶并保持可见，新出现的侧栏行先记录未读数，之后增加时才切换。

命令行**实际发送**需要同时在 `.env` 设置 `AGENT_ALLOW_SEND=1` 并执行 `.venv/bin/python run_agent.py watch --send --ui --provider minimax`（需要多会话时再加 `--switch`）。开始前清空测试输入框，确认按回车发送。运行期间程序会操作鼠标、键盘及剪贴板，请勿同时手动操作窗口。按 Ctrl+C 停止后可恢复开关为 0。

| 终端状态 | 含义 |
| --- | --- |
| draft | 仅打印草稿 |
| blocked / review | 命中拦截规则或模型要求转人工 |
| stale | 复核时会话或消息已变化，取消本次发送 |
| pending | 已尝试提交，等待微信本人气泡出现，暂不重发 |
| confirmed | 读到匹配的本人新气泡，无法据此判断对方是否收到或已读 |
| failed / error | 检查窗口、权限、输入框、网络和模型配置 |

界面识别没有稳定的微信用户 ID。群聊、陌生人、标题不完整或重名可疑的会话会被跳过。不要为不同联系人使用相同备注，也不要在同一数据目录交替使用多个微信账号。窗口滚动、消息过快、相似文本、遮挡和界面升级都可能造成漏识别或错识别。

## 3　配置和数据

所有可调项见 [环境变量示例](.env.example)。修改后重新启动进程。新入口不使用上游的静默白名单覆盖逻辑，也不需要 IM Token。

| 配置项 | 用途 |
| --- | --- |
| DASHSCOPE_API_KEY / DASHSCOPE_BASE_URL | 微信截图识别凭据与地址 |
| AGENT_OCR_MODEL / AGENT_OCR_MAX_TOKENS | 视觉识别模型及输出长度上限 |
| AGENT_PROVIDER | 可选 auto、qwen、deepseek、minimax、glm、kimi、custom，详见 [供应商配置](docs/simulator.md) |
| AGENT_API_KEY / AGENT_BASE_URL / AGENT_MODEL | OpenAI 兼容的聊天补全及 JSON 输出。默认百炼地址下可以复用视觉模型密钥 |
| AGENT_MAX_TOKENS / AGENT_TIMEOUT | 回复长度上限和单次请求超时秒数 |
| AGENT_CONTACTS / AGENT_SPAM_WORDS | 私聊白名单及垃圾词，垃圾词检查会规整大小写、全半角和空白 |
| AGENT_HISTORY_TURNS / AGENT_PERSONA | 参考的近期对话轮数和回复口吻 |
| AGENT_KNOWLEDGE | 正式业务资料的 JSON 路径。未配置时不引用示例业务 |
| AGENT_POLL_SECONDS / AGENT_LAYOUT | 轮询间隔及窗口布局文件 |
| AGENT_ALLOW_SEND | 真实发送总开关，默认关闭 |

**知识库**　复制 [示例资料](config/agent_demo.json) 到 `private/knowledge.json`，或直接通过模拟微信控制台右上角**「导入资料」界面**上传 Word（`.docx`）/ `.txt` / `.md` 或粘贴任意文案，由云端大模型自动整理为标准知识条目并支持热更新测试与导出 `knowledge.json`；也可用命令行批量转换：`.venv/bin/python run_agent.py import 业务资料.docx --out private/knowledge.json --llm --provider minimax`，最后在 `.env` 设置 `AGENT_KNOWLEDGE=private/knowledge.json`。每项包含标题、关键词和内容。云端先做意图识别、指代消解和独立问题改写，再从本地选择至多三条资料作答。离线用关键词和会话主题做规则匹配。时间类问题通过本机时钟获取日期和时间。模型没有任意命令执行权限。

**记忆**　助手只保留通过过滤的最近 200 轮记录，每次按配置取最近若干轮。仅演示回答和已确认的实际回复会作为已答内容。明确表达的称呼、偏好、备注会单独保存，例如「叫我小满」「我喜欢青瓷」「记住周五联系」。草稿和实际发送分别存放在 `data/agent/preview.db` 和 `data/agent/live.db`，均为本机明文 SQLite。截图在临时目录轮换，正常退出时清理。异常退出后请检查残留文件。停止监听后可按备注名清除该联系人的助手记忆。

```sh
.venv/bin/python run_agent.py forget "测试联系人"
```

## 4　测试与项目结构

```sh
.venv/bin/python -m pip install pytest
.venv/bin/python -m pytest -q src/tests/test_personal_agent.py src/tests/test_simulator.py src/tests/test_agent_knowledge.py src/tests/test_knowledge_ingest.py src/tests/test_whitelist.py src/tests/test_mirror.py src/tests/test_mcp_server.py
```

**对外提供标准 MCP 服务（供 Claude / Cursor / Antigravity 等其他 AI 工具调用）**：

```sh
# stdio 模式（推荐，直接配置到各 AI 客户端）
.venv/bin/python run_agent.py mcp --llm --provider minimax
# 或本机 Streamable HTTP 模式（可选 Bearer 鉴权）
AGENT_MCP_TOKEN="your-secret" .venv/bin/python run_agent.py mcp --transport http --port 8771 --llm --provider minimax
```

完整 10 个 Tool / 4 个 Resource 的输入输出协议与客户端接入配置见 [MCP 服务接入指南](docs/mcp.md)。

- `src/agent/desktop.py` 连接上游窗口感知（含 `AdaptiveLayoutParser` 任意尺寸适配）、macOS 操作和标题校验。
- `src/agent/mirror.py` 提供真机镜像桥接（默认只读零风控，支持控制台界面内实时切换「真机自动回复」与未读自动切换）。
- `src/agent/mcp_server.py` 提供标准 MCP JSON-RPC 2.0 服务（stdio 与 loopback Streamable HTTP），对外暴露回复生成、只读抓聊、受控发送、白名单/知识库/记忆管理。
- `src/agent/whitelist.py` 与 `src/agent/whitelist_ui.py` 提供原子持久化热白名单、OCR 抖动归一化与本机管理页。
- `src/agent/ingest.py` 提供 `.docx` / `.txt` / `.md` / 粘贴文本的云端大模型知识库结构化导入与合并。
- `src/agent/monitor.py` 比对消息、防 OCR 气泡/标题抖动、去重、合并连续来信并确认发送状态。
- `src/agent/engine.py` 管理过滤、知识检索、只读时间查询、模型 JSON 模式/纠偏重试及输出校验。
- `src/agent/memory.py` 保存按会话隔离的近况、长期偏好与会话归并迁移（`rename`）。
- `src/agent/simulator.py`、`src/agent/sim/`、`src/agent/server.py` 与 `src/agent/web/` 提供 1:1 双窗口模拟微信与本地调试台。
- [技术架构文档](docs/agent-architecture.md) 与 [验收与扩展说明](docs/agent-acceptance.md) 包含完整架构图、版本适配、语音和文件处理设计。

完整仓库保留 `README.upstream.md`、`run_bot.py` 以及原始子模块。旧入口使用另一套发送设置，可能直接向联系人发送消息。精简包仅包含新入口所需模块、测试、说明和演示文件。上游采用 [MIT 许可](LICENSE)。
