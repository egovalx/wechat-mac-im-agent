# 知回 · macOS 个人微信自动回复助手

知回面向个人微信私聊。它复用 [WeChat Mac RPA](https://github.com/wq19901103wq/wechat-mac-rpa/tree/22ae61a) 的窗口识别、会话切换与文本发送模块，按联系人过滤新消息，结合对话记忆和本地资料生成回复。新入口是 `run_agent.py`，可独立使用，无需配置 Digital Human 实例。

> **使用范围与风险声明**　本项目仅用于个人学习、技术研究、功能演示和受控测试，不承诺适用于生产环境或商业落地。个人微信自动化可能受到微信平台规则、客户端版本变化、系统权限、账号限制和隐私合规要求影响。请使用专用测试账号和已获授权的会话，不要录入或上传未经授权的敏感信息，并自行确认平台规则、法律法规和数据处理授权。安全镜像只表示 AI 回复不会发往真实微信，不代表平台风控、账号安全、隐私或合规风险为零。

**先试双窗口**　安装依赖后，双击 [启动模拟微信.command](启动模拟微信.command) 离线体验，或在 `.env` 配置模型密钥（默认通义千问 Qwen，也支持 `AGENT_PROVIDER=minimax/deepseek/glm/kimi/custom`）后双击 [启动云端模拟微信.command](启动云端模拟微信.command)。如需连接真实 Mac 微信，双击 **[启动真机镜像模拟.command](启动真机镜像模拟.command)**（自动跟随 `.env` 中的 `AGENT_PROVIDER`，也可用命令行 `.venv/bin/python run_agent.py mirror --windows --llm --provider qwen` 指定）：默认以**「安全镜像（仅模拟机，降低误发风险）」**启动——只读抓取真实微信消息同步到 1:1 模拟微信中，所有 AI 回复仅落在模拟窗口；验证满意后，可**直接在镜像控制台顶部一键切换为「真机自动回复」**（无需改 `.env` 或重启，随时可一键切回安全镜像）。模拟微信（1:1 复刻 Mac 微信 4.x 浅色/深色外观）和抓取控制台是两个独立的 Mac 窗口，支持按 ⌘1 / ⌘2 唤出或恢复最小化窗口，按 ⌘3 只看聊天。在「知识库」页签点「测知识库」可复测 22 条示例知识库下的 **18 组共 30 轮**合成对话（覆盖多课程隔离、指代消解、否定前提、原文保真与反答非所问）。详细用法、各家模型配置和验证步骤见 [模拟器说明](docs/simulator.md) 与 [技术架构文档](docs/agent-architecture.md)。交付目录包含 [云端逐轮问答](deliverables/kb-review.md)、[新版 1:1 聊天演示](deliverables/sim.mp4) 与 [浅色](deliverables/sim-window.png) / [深色](deliverables/sim-dark-window.png) 实测截图。

> 根目录各启动脚本说明：`启动模拟微信.command`（离线模拟）、`启动云端模拟微信.command`（云端模拟）、`启动真机镜像模拟.command`（连接真机微信，界面内可切换安全镜像 / 真机自动回复）；`切换微信版本.command` 为原上游仓库 `run_bot.py` 遗留的历史快照脚本，与知回（`run_agent.py`）无关。

### 三种启动模式

三个启动脚本对应不同的依赖和风险层级。它们共用 `Monitor → Agent → Knowledge → Memory` 核心链路，区别在于消息来源和回复是否接触真实微信。

| 模式 | 启动方式 | 消息来源 | 回复位置 | 主要用途 |
| --- | --- | --- | --- | --- |
| 离线模拟 | `启动模拟微信.command` 或 `run_agent.py sim --windows` | 项目内置的合成会话 | 模拟微信窗口 | 不配置密钥时验证路由、记忆、知识库和安全规则 |
| 云端模拟 | `启动云端模拟微信.command` 或 `run_agent.py sim --windows --llm --provider qwen` | 项目内置的合成会话 | 模拟微信窗口 | 验证真实 LLM 的规划、检索、追问和回复质量，会产生模型用量 |
| 真机镜像 | `启动真机镜像模拟.command` 或 `run_agent.py mirror --windows --llm --provider qwen` | 只读抓取真实 Mac 微信 | 默认只落在模拟微信窗口 | 在不向真实微信发送的情况下验证 OCR、联系人识别、未读同步和整条链路 |

真机镜像启动后默认处于“安全镜像”状态。控制台中的“真机自动回复”是该模式的可选子状态，开启后才会把回复发送到真实微信，并且仍受白名单、发送开关、权限和标题复核限制。三种模式按“离线逻辑验证 → 云端回复验证 → 真实界面只读验证”的顺序递进，便于在接触真实账号前逐步发现问题和控制误发风险。

### 消息处理与控制台时序

```mermaid
sequenceDiagram
    actor User as 微信用户或模拟来信
    participant Monitor as 消息监听与发送
    participant Agent as 知回 Agent
    participant Memory as 会话记忆
    participant KB as 本地知识库
    participant Vector as 向量召回
    participant LLM as 云端模型
    participant UI as 抓取控制台

    rect rgb(229, 239, 250)
        Note over User,LLM: 消息预处理与决策
        User->>Monitor: 桌面微信或模拟窗口的新消息
        Monitor->>Agent: 文本与会话标识
        Agent->>Agent: 白名单、消息类型、去重与隐私检查
        break 消息被拦截
            Agent-->>UI: 记录拦截原因
        end
        Agent->>Memory: 读取当前联系人的已确认对话与偏好
        Memory-->>Agent: 当前会话上下文
        alt 云端模式且需要规划
            Agent->>LLM: 来信、近期对话和知识目录
            LLM-->>Agent: 独立问题、意图与候选标题
        else 本地处理
            Agent->>Agent: 规则匹配或处理时钟等明确请求
        end
    end

    rect rgb(230, 246, 236)
        Note over Agent,LLM: 查找证据与生成回复
        alt 业务问答
            Agent->>KB: 按问题范围和标题取资料
            KB-->>Agent: 原文资料与可核算数据
            alt 需要云端生成
                Agent->>LLM: 组装来信、记忆与资料
                opt 模型调用 search_knowledge
                    LLM->>Agent: 独立检索问题
                    Agent->>KB: 优先按关键词查找
                    opt 关键词未命中且允许语义召回
                        Agent->>Vector: 百炼生成查询向量，与 SQLite 缓存比较
                        Vector-->>Agent: 相似度达标的知识条目
                    end
                    Agent-->>LLM: 回填命中条目的内容
                end
                LLM-->>Agent: 回复文本
                Agent->>Agent: 核对数字、服务承诺与资料
            else 离线回复或引用原文
                Agent->>Agent: 按资料和规则生成
            end
        else 云端闲聊或软性咨询
            Agent->>LLM: 来信与当前会话上下文
            LLM-->>Agent: 回复文本
        else 澄清、资料不足或本地操作
            Agent->>Agent: 生成澄清、确认提示或操作结果
        end
    end

    rect rgb(251, 241, 224)
        Note over Monitor,UI: 输出与记录
        Agent->>Memory: 记录本轮处理结果
        Agent-->>Monitor: 回复草稿或拦截结果
        opt 允许发送且发送前复核通过
            Monitor-->>User: 模拟回复或真实发送
            Monitor->>Memory: 更新发送确认状态
        end
        Monitor-->>UI: 改写、资料、工具命中及处理状态
    end
```

「导入资料」走独立的入库流程。Word、PDF 或文本 → 提取内容 → 按章节、问答和表格切块 → 预览 FAQ 条目 → 应用知识库 → 后台更新向量缓存。控制台的「向量召回」记录显示命中的条目标题，「测知识库」用于回归问答。

### 演示视频与回归用例

- 录屏展示了知识库导入、微信来信监听、多轮追问、收件登记、时间查询和隐私拦截。[下载知回演示原件（MOV，约 122 MB）](deliverables/zhihui-demo.mov)
- 回归集包含 57 条对话和 2 条控制台用例，附输入、预期与界面验收步骤。[查看 badcase 回归用例](deliverables/badcase-regression.md)

## 1　安装与试用

建议在 macOS 上使用 Python 3.11 和 Git。在解压后的目录或仓库根目录执行以下命令。已有虚拟环境时可跳过创建步骤。

首次安装还需要 Apple 的命令行开发者工具。它提供 `git` 和原生双窗口启动器所需的 `swiftc`，不需要安装完整 Xcode。

```sh
xcode-select --install
```

如果项目尚未下载，可以先执行：

```sh
cd ~/Desktop
git clone https://github.com/egovalx/wechat-mac-im-agent.git
cd wechat-mac-im-agent
git submodule update --init --recursive
```

```sh
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements-agent.txt
cp -n .env.example .env
chmod 600 .env
.venv/bin/python run_agent.py sim --windows
```

也可运行 `.venv/bin/python run_agent.py web`，打开 [本机调试台](http://127.0.0.1:8765)，按 Ctrl+C 停止。端口被占用时可传 `--port 8766`。离线模式使用规则回复，无需 Key。调试台只绑定本机，所有标签页共享演示会话，重启服务会清空。调试台没有操作微信的接口。

MiniMax 读取 `MINIMAX_API_KEY` 或 `MINIMAX_KEY`。使用通义千问时，在 `.env` 填写百炼的 `DASHSCOPE_API_KEY`，或单独填写回复模型的 `AGENT_API_KEY`。已经配置环境变量 `QWEN_API_KEY` 时，可在 `.env` 写入 `DASHSCOPE_API_KEY=${QWEN_API_KEY}`，避免复制密钥。命令行环境变量优先。以下命令会产生模型用量。

当前推荐的千问配置如下。`qwen-plus` 负责检索规划和回复生成，每条消息最多执行一次 `plan` 和一次 `generate`。`qwen3.7-flash` 负责真实微信整窗截图识别。模拟器不调用视觉模型，真实镜像和 `watch` 才会使用 OCR 配置。

```env
AGENT_PROVIDER=qwen
AGENT_MODEL=qwen-plus
AGENT_MAX_TOKENS=512
AGENT_TIMEOUT=25

AGENT_OCR_MODEL=qwen3.7-flash
AGENT_OCR_MAX_TOKENS=4096
```

模型名称和各项上限也可以使用供应商专属变量配置，完整变量见 [.env.example](.env.example)。当前回复温度由代码固定为 `0.1`，视觉识别温度固定为 `0` 并关闭思考。视觉请求超时取 `AGENT_TIMEOUT` 和 12 秒中的较小值。修改 `.env` 后必须重启当前进程。

```sh
.venv/bin/python run_agent.py sim --windows --llm --provider qwen
.venv/bin/python run_agent.py demo --llm
.venv/bin/python run_agent.py web --llm
```

### 快速验证模型行为

在模拟器中选择白名单联系人“林晓”，依次发送以下问题。离线模式可以验证规则和记忆，云端模式可以额外观察 `plan`、知识检索和回复生成。

| 输入 | 预期行为 |
| --- | --- |
| `以后叫我小满`，然后问 `你记得我叫什么吗？` | 保存并读取该联系人的长期称呼 |
| `周末有陶艺课吗？` | 识别为 `answer`，引用周末课程资料 |
| `那多少钱呢？` | 结合上一轮课程上下文，回答每人 168 元 |
| 直接问 `那多少钱？` | 识别为 `clarify`，先询问具体对象 |
| `工作日有陶艺课吗？` | 遵守知识库的否定前提，不把周末课程回答成工作日课程 |
| `店里有停车位吗？` | 识别为 `missing`，提示资料不足或需要人工确认 |
| `我想退款` | 识别为 `review`，转人工，不承诺已完成退款 |
| `刷单返利，兼职日结` | 在模型调用前拦截，不写入记忆 |

模拟器控制台的“测知识库”会自动执行 18 组、30 轮合成对话。真实镜像还应单独检查当前聊天名、侧栏未读数、消息方向和窗口异常提示。`qwen3.7-flash` 的识别失败时不得继续发送。

系统状态、白名单、联系人记忆和受控发送属于内部工具能力，不会开放给普通微信联系人。需要在已认证的 MCP 或管理入口中调用这些能力，避免把模型配置、权限、白名单和其他本地运行信息通过聊天回复给对方。模拟微信窗口只演示面向联系人的知识库问答、记忆和安全回复。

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
.venv/bin/python run_agent.py watch --ui --provider qwen
```

**白名单零重启热管理**　真机运行 `mirror` 或 `watch` 时无需改 `.env` 或重启进程：启动时加 `--ui`（或在另一终端运行 `.venv/bin/python run_agent.py contacts`）会打开本机白名单热管理页 `http://127.0.0.1:8769`，有白名单外陌生人发来私聊会自动出现在「待放行」列表，点「+ 立即加入白名单」即刻生效；白名单与会话匹配会自动归一化视觉 OCR 的连字符（`-`/`--`/`—`）、中点、Emoji 与中文空格抖动，避免重复联系人或刷丢聊天记录。也可直接用命令实时放行/移出：

```sh
.venv/bin/python run_agent.py allow "新客户备注名"
.venv/bin/python run_agent.py deny "新客户备注名"
.venv/bin/python run_agent.py allow
```

默认监听当前会话，每次轮询完成后等待 3 秒。首帧仅用于识别已有消息。请在出现「微信窗口读取成功」后，从测试账号发一条新消息。可选的 `watch --switch` 会点击侧栏中白名单联系人的新增未读并改变已读状态。请将测试会话置顶并保持可见，新出现的侧栏行先记录未读数，之后增加时才切换。

命令行**实际发送**需要同时在 `.env` 设置 `AGENT_ALLOW_SEND=1` 并执行 `.venv/bin/python run_agent.py watch --send --ui --provider qwen`（需要多会话时再加 `--switch`）。开始前清空测试输入框，确认按回车发送。运行期间程序会操作鼠标、键盘及剪贴板，请勿同时手动操作窗口。按 Ctrl+C 停止后可恢复开关为 0。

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
| AGENT_API_KEY / AGENT_BASE_URL / AGENT_MODEL | OpenAI 兼容的聊天补全、JSON 输出和模型名称 |
| AGENT_MAX_TOKENS / AGENT_TIMEOUT | 回复长度上限和单次请求超时秒数。当前推荐回复模型为 `qwen-plus`、512 tokens、25 秒 |
| AGENT_OCR_MODEL / AGENT_OCR_MAX_TOKENS | 真实微信整窗视觉识别。当前推荐 `qwen3.7-flash`、4096 tokens。温度 0、关闭思考和不重试由代码固定，超时取 `AGENT_TIMEOUT` 与 12 秒中的较小值 |
| AGENT_CONTACTS / AGENT_SPAM_WORDS | 私聊白名单及垃圾词，垃圾词检查会规整大小写、全半角和空白 |
| AGENT_HISTORY_TURNS / AGENT_PERSONA | 参考的近期对话轮数和回复口吻 |
| AGENT_KNOWLEDGE | 正式业务资料的 JSON 路径。未配置时不引用示例业务 |
| AGENT_POLL_SECONDS / AGENT_LAYOUT | 轮询间隔及窗口布局文件 |
| AGENT_ALLOW_SEND | 真实发送总开关，默认关闭 |

**知识库**　控制台右上角的「导入资料」支持上传 Word、带文字层的 PDF、TXT、Markdown、JSON，也支持粘贴文案。云端整理长文档时优先保留章节、问答和表格行，续块带上章节或表头供模型理解。检查预览后可追加、替换或导出 `knowledge.json`。扫描版 PDF 需先做 OCR。更新到支持 PDF 的版本后，重新执行 `.venv/bin/python -m pip install -r requirements-agent.txt` 安装依赖。

也可用 `.venv/bin/python run_agent.py import 业务资料.pdf --out private/knowledge.json --llm --provider qwen` 批量导入，随后在 `.env` 设置 `AGENT_KNOWLEDGE=private/knowledge.json`。云端先做意图识别、指代消解和独立问题改写，再选资料作答。模型可调用只读的 `search_knowledge` 和 `get_contact_memory`，工具结果会回填并参与事实核验，最多执行两轮。离线用关键词和会话主题做规则匹配。时间类问题通过本机时钟获取日期和时间。模型没有任意命令执行权限。

**向量召回**　云端模式配置百炼密钥后默认启用。启动时后台补齐当前知识库的向量，应用导入或修改后补齐变更条目。默认模型为 `text-embedding-v4`，向量缓存于本机的 `data/agent/knowledge_embeddings.sqlite3`。`search_knowledge` 优先查关键词，未命中时按条件请求查询向量，每轮最多一次。待索引的知识文本和语义查询会提交给百炼。已有 `.env` 如写着 `AGENT_EMBEDDING_ENABLED=0`，改成 `1` 后重启。需要手动补建索引时运行 `.venv/bin/python run_agent.py index-knowledge`，演示资料加 `--demo`。离线模拟或缺少百炼密钥时使用规则或关键词检索。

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
.venv/bin/python run_agent.py mcp --llm --provider qwen
# 或本机 Streamable HTTP 模式（可选 Bearer 鉴权）
AGENT_MCP_TOKEN="your-secret" .venv/bin/python run_agent.py mcp --transport http --port 8771 --llm --provider qwen
```

完整 10 个 Tool / 4 个 Resource 的输入输出协议与客户端接入配置见 [MCP 服务接入指南](docs/mcp.md)。

MCP 服务需要配置到 Claude Desktop、Cursor 或其他 MCP 客户端后，才能在外部问答界面中使用。连接成功后可以直接询问“查询手捏陶体验课多少钱”“查看林晓最近的对话记忆”或“检查当前微信版本和权限”。先测试 `generate_reply`、`search_knowledge`、`get_contact_memory` 和 `get_runtime_status`，`send_wechat_reply` 默认是 `dry_run`，不要在首次验证时开启真实发送。普通微信联系人不会获得这些内部 Tool 的调用权限，`src/agent/mcp_server.py` 应部署在受控的本机管理或已认证客户端中。

### 代码结构

- `run_agent.py` 是启动入口，负责模拟、真机镜像、监听、导入和 MCP 等子命令。
- `src/agent/desktop.py` 连接上游窗口感知（含 `AdaptiveLayoutParser` 任意尺寸适配）、macOS 操作和标题校验。
- `src/agent/mirror.py` 提供真机镜像桥接（默认只读并降低误发风险，支持控制台界面内实时切换「真机自动回复」与未读自动切换）。
- `src/agent/mcp_server.py` 提供标准 MCP JSON-RPC 2.0 服务（stdio 与 loopback Streamable HTTP），对外暴露回复生成、只读抓聊、受控发送、白名单/知识库/记忆管理。
- `src/agent/whitelist.py` 与 `src/agent/whitelist_ui.py` 提供原子持久化热白名单、OCR 抖动归一化与本机管理页。
- `src/agent/ingest.py` 提供 `.docx` / `.pdf` / `.txt` / `.md` 和粘贴文本的知识库结构化导入与合并。
- `src/agent/knowledge.py` 负责意图范围校正、规则检索、多课程隔离和本地核算。
- `src/agent/embeddings.py` 负责百炼向量化、SQLite 索引缓存和相似度召回。`src/agent/tools.py` 将检索、记忆读取和时钟查询提供给回复模型。
- `src/agent/monitor.py` 比对消息、防 OCR 气泡/标题抖动、去重、合并连续来信并确认发送状态。
- `src/agent/engine.py` 管理过滤、知识检索、只读时间查询、模型 JSON 模式/纠偏重试及输出校验。
- `src/agent/memory.py` 保存按会话隔离的近况、长期偏好与会话归并迁移（`rename`）。
- `src/agent/simulator.py`、`src/agent/sim/`、`src/agent/server.py` 与 `src/agent/web/` 提供 1:1 双窗口模拟微信与本地调试台。
- `src/tests/` 存放自动化测试。`deliverables/` 存放演示和验收材料。
- [技术架构文档](docs/agent-architecture.md) 与 [验收与扩展说明](docs/agent-acceptance.md) 包含完整架构图、版本适配、语音和文件处理设计。

## 5　常见问题

| 现象 | 处理方式 |
| --- | --- |
| `git version did not run successfully` 或要求 `xcode-select` | 执行 `xcode-select --install`，完成安装后重新运行依赖安装 |
| 启动窗口提示微信尺寸异常，例如 `280×380` | 退出登录小窗或二维码窗口，只保留已登录的微信主窗口并最大化，再执行 `run_agent.py doctor`。这通常表示抓到了辅助窗口，不是模型错误 |
| 云端模式提示缺少密钥 | 检查 `.env` 中的供应商密钥、`AGENT_PROVIDER` 和启动命令中的 `--provider`，修改后重启进程 |
| 端口被占用 | 为 `web`、`sim` 或 HTTP MCP 传入其他端口，例如 `--port 8768`，并关闭旧进程 |
| 真实镜像能读消息但没有回复 | 检查联系人是否在白名单、模型是否启用 `--llm`、截图权限是否授予实际启动程序，以及控制台是否仍处于暂停状态 |

真实微信模式出现 OCR、窗口布局或发送状态异常时，先停留在安全镜像或草稿模式，保存 `doctor` 输出和控制台日志，再按 [验收与扩展说明](docs/agent-acceptance.md) 的真机步骤复现。不要在窗口异常时开启真机自动回复。

完整仓库保留 `README.upstream.md`、`run_bot.py` 以及原始子模块。旧入口使用另一套发送设置，可能直接向联系人发送消息。精简包仅包含新入口所需模块、测试、说明和演示文件。上游采用 [MIT 许可](LICENSE)。
