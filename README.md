# 知回 · macOS 个人微信自动回复助手

知回面向个人微信私聊。它复用 [WeChat Mac RPA](https://github.com/wq19901103wq/wechat-mac-rpa/tree/22ae61a) 的窗口识别、会话切换与文本发送模块，按联系人过滤新消息，结合对话记忆和本地资料生成回复。新入口是 `run_agent.py`，可独立使用，无需配置 Digital Human 实例。

**先试双窗口**　安装依赖后，双击 [启动模拟微信.command](启动模拟微信.command) 离线体验，或配置 MiniMax 密钥后双击 [启动云端模拟微信.command](启动云端模拟微信.command)。如需**真机镜像模拟（零风控）**——只读抓取真实 Mac 微信消息同步到 1:1 模拟微信中，并让 AI 自动回复仅落在模拟微信窗口（绝不操作或发送到真实微信），可双击 [启动真机镜像模拟.command](启动真机镜像模拟.command) 或运行 `.venv/bin/python run_agent.py mirror --windows --llm --provider minimax`。模拟微信（1:1 复刻 Mac 微信 4.x 浅色/深色外观）和抓取控制台是两个独立的 Mac 窗口。按 ⌘3 只看聊天，按 ⌘2 调出控制台。在「知识库」页签点「测知识库」可复测 22 条示例知识库下的 **18 组共 30 轮**合成对话（覆盖多课程隔离、指代消解、否定前提、原文保真与反答非所问）。详细用法、各家模型配置和验证步骤见 [模拟器说明](docs/simulator.md)。交付目录包含 [云端逐轮问答](deliverables/kb-review.md)、[新版 1:1 聊天演示](deliverables/sim.mp4) 与 [浅色](deliverables/sim-window.png) / [深色](deliverables/sim-dark-window.png) 实测截图。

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

1. 登录 Mac 微信，打开一个私聊，保持桌面解锁、窗口可见。建议先使用约 880 × 640 逻辑点或更大的窗口，停留在消息列表底部。
2. 在「系统设置 → 隐私与安全性」为实际启动程序的终端或 IDE 开启屏幕录制。切换和发送还需辅助功能权限，按系统提示允许控制 System Events。授权后重启终端。新入口通过系统 Quartz 点击，无需另装 cliclick。
3. 设置 `.env` 中的 `DASHSCOPE_API_KEY` 和 `AGENT_CONTACTS`。后者填写测试联系人的**完整且唯一**的私聊备注名，用英文逗号分隔。空白时拒绝启动监听。保留 `AGENT_ALLOW_SEND=0`。
4. 先执行下列检查。第一条只报告权限和配置，第二条读取当前窗口一次。第三条持续等待新消息，只把回复草稿打印到终端。

```sh
.venv/bin/python run_agent.py doctor
.venv/bin/python run_agent.py watch --once
.venv/bin/python run_agent.py watch --ui
```

**白名单零重启热管理**　真机运行 `watch` 时无需改 `.env` 或重启进程：启动时加 `--ui`（或在另一终端运行 `.venv/bin/python run_agent.py contacts`）会打开本机白名单热管理页 `http://127.0.0.1:8769`，有白名单外陌生人发来私聊会自动出现在「待放行」列表，点「+ 立即加入白名单」在下一轮轮询即刻生效；也可直接用命令实时放行/移出：

```sh
.venv/bin/python run_agent.py allow "新客户备注名"
.venv/bin/python run_agent.py deny "新客户备注名"
.venv/bin/python run_agent.py allow
```

默认监听当前会话，每次轮询完成后等待 3 秒。首帧仅用于识别已有消息。请在出现「微信窗口读取成功」后，从测试账号发一条新消息。可选的 `watch --switch` 会点击侧栏中白名单联系人的新增未读并改变已读状态。请将测试会话置顶并保持可见，新出现的侧栏行先记录未读数，之后增加时才切换。

**实际发送**需要同时在 `.env` 设置 `AGENT_ALLOW_SEND=1` 并执行 `.venv/bin/python run_agent.py watch --send`。需要多会话时再加 `--switch`。开始前清空测试输入框，确认按回车发送。运行期间程序会操作鼠标、键盘及剪贴板，请勿同时手动操作窗口。按 Ctrl+C 停止后可恢复开关为 0。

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
.venv/bin/python -m pytest -q src/tests/test_personal_agent.py
```

- `src/agent/desktop.py` 连接上游窗口感知、macOS 操作和标题校验。
- `src/agent/monitor.py` 比对消息、去重、合并连续来信并确认发送状态。
- `src/agent/engine.py` 管理过滤、知识检索、只读时间查询、模型输入及输出校验。
- `src/agent/memory.py` 保存按会话隔离的近况和长期偏好。
- `src/agent/server.py` 和 `src/agent/web/` 提供本地模拟调试台。
- [验收与扩展说明](docs/agent-acceptance.md) 包含版本适配、语音和文件处理设计。

完整仓库保留 `README.upstream.md`、`run_bot.py` 以及原始子模块。旧入口使用另一套发送设置，可能直接向联系人发送消息。精简包仅包含新入口所需模块、测试、说明和演示文件。上游采用 [MIT 许可](LICENSE)。
