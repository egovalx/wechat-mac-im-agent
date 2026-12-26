# 模拟微信与知识库验收

## 双窗口演示

在 macOS 上按 [README](../README.md) 安装 Python 依赖。首次启动原生窗口需要 Xcode 命令行工具中的 `swiftc`，会在 `data/bin` 构建本机启动器。Finder 双击 [启动模拟微信.command](../启动模拟微信.command) 进入离线模式。需要真实云端回答时，先配置密钥，再双击 [启动云端模拟微信.command](../启动云端模拟微信.command)，默认选用 MiniMax。也可以在仓库运行以下任一命令。

```sh
.venv/bin/python run_agent.py sim --windows
.venv/bin/python run_agent.py sim --windows --llm --provider minimax
```

⌘1 显示模拟微信，⌘2 显示抓取控制台，⌘3 隐藏控制台，⌘Q 退出。两个窗口独立移动、缩放和隐藏。聊天窗口按 [Mac 微信 4.x 桌面端界面](https://www.ithome.com/0/926/125.htm) 1:1 复刻了浅色纯白聊天区 / 深色分层炭灰、毛玻璃侧栏、圆形新建按钮、6/9 宫格群聊拼图头像、文件卡片与语音气泡、拖拽调高输入区、右侧聊天信息抽屉和右键菜单（置顶、免打扰、引用、撤回），使用虚构人物和工作室，没有复刻真实账号的数据、登录或联网功能。控制台负责注入来信、查看全部知识库条目、运行日志、深浅色切换、重置和自动化测试报告。

不使用 Swift 时可用浏览器运行。在项目目录执行以下任一命令，然后分别打开两个页面。相同端口的窗口自动配对。

```sh
.venv/bin/python run_agent.py sim
.venv/bin/python run_agent.py sim --llm --provider minimax --port 8768
```

| 模式 | 聊天窗口 | 控制台 |
| --- | --- | --- |
| 本地 | [打开聊天](http://127.0.0.1:8767/) | [注入来信](http://127.0.0.1:8767/control) |
| 云端示例 | [打开聊天](http://127.0.0.1:8768/) | [注入来信](http://127.0.0.1:8768/control) |

默认每个端口只接入一对同名房间。并行演示时，在聊天和控制台地址末尾都加 `?room=demo2`。刷新控制台会重建内存，退出服务后清空模拟数据。页面不提供写入密钥或开启云服务的接口。

## 从咨询到追问

1. 在控制台确认模型名称，保持「自动轮询」开启。选择白名单内的林晓，在「模拟来信」输入「周六去玩手捏陶，人均得花多少呀？」或「拉坯体验课多少钱？」。等到出现绿色回复气泡后，再注入「那我们俩呢？」。
2. 检查实际气泡是否按对应课程准确合计金额（手捏陶 2 人 336 元 / 拉坯 2 人 456 元）。控制台会列出独立问题、资料来源、回复和确认状态，点击右上角「资料」可随时查看全部 22 条知识库。单步模式下需要分别执行抓取与确认，收到其他联系人新消息时还要先执行会话切换。
3. 在「知识库」页签点击「测知识库」。18 组共 30 轮分别检查指代消解、口语询价、多课程价格与时长隔离（手捏陶 / 拉坯 / 釉下彩绘）、营业时间与开课时间区分、否定前提（工作日没空问周末）、问题纠正、多意图、着装携带、年龄亲子、宠物饮食、作品保管与烧裂原文保真、无上下文澄清，以及停车位/打折/退款/实时余位等反答非所问拦截。点击结果可展开原问题、改写、来源和回复。云端模式还会显示本轮调用次数和用量，标明直接引用原文或本地处理的情形。导出的 JSON 包括逐轮判定和耗时。每组重建测试记忆，整套结束后恢复手动会话。
4. 在「收发测试」点击「一键测试」。12 项检查覆盖历史去重、新增未读、联系人隔离、连续消息、拦截、草稿保护及发送复核等。该套始终离线。重置会清空手动对话与模拟器记忆。

## 切换回复模型

启动命令的 `--provider` 优先于 `.env` 的 `AGENT_PROVIDER`。在 `sim`、`web`、`demo` 使用云模型时需显式加 `--llm`。示例命令如下。

```sh
.venv/bin/python run_agent.py sim --windows --llm --provider qwen
.venv/bin/python run_agent.py sim --windows --llm --provider deepseek
.venv/bin/python run_agent.py sim --windows --llm --provider minimax
.venv/bin/python run_agent.py sim --windows --llm --provider glm
.venv/bin/python run_agent.py sim --windows --llm --provider kimi
```

| 供应商与接口文档 | 默认回复模型 | 密钥变量 | 模型变量 |
| --- | --- | --- | --- |
| [MiniMax](https://platform.minimax.cn/docs/api-reference/text-openai-api) | MiniMax-M3.1-Flash | MINIMAX_API_KEY 或 MINIMAX_KEY | MINIMAX_MODEL |
| [通义千问](https://help.aliyun.com/zh/model-studio/compatibility-of-openai-with-dashscope) | qwen-plus | DASHSCOPE_API_KEY 或 QWEN_API_KEY | QWEN_MODEL |
| [DeepSeek](https://api-docs.deepseek.com/zh-cn/) | deepseek-flash | DEEPSEEK_API_KEY | DEEPSEEK_MODEL |
| [智谱](https://docs.bigmodel.cn/cn/guide/start/quick-start) | glm-5.4 | ZHIPU_API_KEY 或 GLM_API_KEY | GLM_MODEL |
| [Kimi](https://platform.kimi.com/docs/get-api-key) | kimi-k3.1-pro | MOONSHOT_API_KEY 或 KIMI_API_KEY | KIMI_MODEL |

模型名与长度上限分别通过对应的 `*_MODEL` 和 `*_MAX_TOKENS` 修改，参考 [.env.example](../.env.example)。MiniMax 的限制包含思考消耗，M3.1 使用 low 档。每家使用自己的官方地址和专属密钥，缺少密钥时停止，无跨供应商回退。需要使用代理或自建兼容接口时，设置 `AGENT_PROVIDER=custom`，单独提供 `AGENT_BASE_URL`、`AGENT_API_KEY`、`AGENT_MODEL`。原有的 `auto` 配置仍可用。切换回复模型不会改变真实客户端的截屏识别配置。

## 数据边界与知识库

- 模拟器只绑定本机回环地址。自动点击、输入、复制、粘贴和回车都通过隔离的浏览器操作接口完成，自动操作的剪贴板只在内存中。没有桌面截图、真实微信窗口、系统按键或系统剪贴板操作。模拟窗口与控制台之间使用同源 WebSocket，模拟会话仍经过项目的 Monitor、ChatListClicker 和发送复核流程。
- 默认使用 [虚构的陶艺知识库](../config/agent_demo.json)。模拟器忽略真实白名单、真实发送开关和私有知识库路径。云端模式会把本轮模拟来信、当前联系人近期上下文、称呼偏好、知识目录及命中资料发给所选供应商。请勿录入敏感信息，调用会消耗额度。启动云端模拟也不会调用真实微信的视觉识别接口。
- 「导入资料」支持 Word、带文字层的 PDF、TXT、Markdown 和 JSON。配置百炼密钥的云端模式默认在后台生成知识向量。检索工具使用向量召回时，模拟来信的运行记录会列出命中的条目标题。需要关闭时可在 `.env` 设置 `AGENT_EMBEDDING_ENABLED=0`。
- 云端先用目录、当前问题和对话历史做意图判断、指代消解与问题改写，再从本地精确选择最多三条原文，生成回复。标题或字段不合法时允许重新检索一次，持续无效时停止。生成阶段不会重复发送。金额由本地按人数和单价核算。资料中明确没有的事项会在本地拦下，直接提示需要确认。指代不清时先追问。未确认的历史回答不会当成已发信息。结构错误、模型超时、触发金额检查时不会发出错误文本。数值检查覆盖部分常见单位，不能证明每次回答都正确。
- 每项的必填字段为唯一的 `title`、非空 `keywords` 数组和 `answer`。可选字段 `topic` 表示主题词，`question` 是本地改写的标准问句，`duration` 引用同一主题下的时长条目，`unit_price` 为每人整数单价，`unavailable` 标记这份资料无法回答的问法。若补入退款等新资料，需同步移除相应的排除词。`verbatim` 为 true 时保留知识库原文，例如从制作完成到烧好的周期、预约所需信息和确认人。这类问题由模型选出条目，程序直接引用原文，避免把等待时间错放到烧好之后。该方式适用于小型问答库。

## 复测方法

自动化验收额外需要 pytest、Playwright 和 Chromium。录像还需要本机 ffmpeg。以下命令在仓库根目录运行，浏览器验证需要先启动上面的对应端口。最后一行会产生 MiniMax 模型用量。

```sh
.venv/bin/python -m pip install pytest playwright==1.58.0
.venv/bin/python -m playwright install chromium
.venv/bin/python -m pytest -q src/tests/test_personal_agent.py src/tests/test_simulator.py src/tests/test_agent_knowledge.py
.venv/bin/python -m scripts.verify_simulator --knowledge
.venv/bin/python -m scripts.verify_simulator --video
.venv/bin/python -m scripts.verify_simulator --width 904 --height 650 --scale 2 --dark --name sim-dark
.venv/bin/python -m scripts.verify_simulator --ocr --scale 2
.venv/bin/python -m scripts.verify_simulator --port 8768 --knowledge --cloud
```

常规测试在两个独立浏览器上下文运行，从已渲染的模拟消息列表和气泡构造识别结果。另有一条浅色 2× 像素测试，Apple Vision 只识别浏览器生成的合成窗口截图，通过未读定位、切换到陈屿、模拟输入回车、重新读取本人气泡来确认。两种路径均不能证明真实微信的识别率、兼容性或账号安全。

交付目录包含 [纯聊天窗口录像](../deliverables/sim.mp4)、[收发测试](../deliverables/sim-report.json)、[浅色窗口](../deliverables/sim-window.png)、[深色窗口](../deliverables/sim-dark-window.png)、[OCR 轨迹](../deliverables/sim-ocr.json)、[离线问答](../deliverables/kb-report.json)、[云端问答](../deliverables/kb-cloud-report.json) 和 [逐轮阅读版](../deliverables/kb-review.md)。离线与云端测试共用问题和断言，分别保留报告。
