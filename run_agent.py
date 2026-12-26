#!/usr/bin/env python3
"""Independent entrypoint for the personal assistant and the safe local simulator."""

import argparse
import os
from uuid import uuid4

from src.agent.engine import Agent, Event, LanguageModel, ModelError, offline
from src.agent.memory import Memory
from src.agent.providers import PROVIDERS
from src.agent.settings import DEMO_CONTACTS, ROOT, Settings


def demo(agent, llm):
    print("合成会话 · 不读取或操作微信 ·", agent.cfg.model if llm else "离线规则")
    examples = [
        (0, "以后叫我小满"),
        (0, "周末有陶艺课吗？"),
        (0, "那多少钱呢？"),
        (1, "你记得我叫什么吗？"),
        (0, "你记得我叫什么吗？"),
        (0, "刷单返利，兼职日结"),
        (2, "你好，想约一节课"),
    ]
    for index, text in examples:
        contact = DEMO_CONTACTS[index]
        decision = agent.handle(Event(uuid4().hex, contact, text), demo=True)
        print(f"{contact}  {text}\n  → [{decision.intent}] {decision.reply or '未回复'}", flush=True)


def main():
    parser = argparse.ArgumentParser(description="知回 · 个人微信助手（无参数时执行离线演示）")
    commands = parser.add_subparsers(dest="command")
    for cmd, help_text in (("demo", "运行合成会话"), ("web", "打开本地调试台")):
        sub = commands.add_parser(cmd, help=help_text)
        sub.add_argument("--llm", action="store_true", help="将演示输入和示例资料提交给配置的模型")
        sub.add_argument("--provider", choices=[*PROVIDERS, "custom"], help="选择云端供应商，需配合 --llm")
        if cmd == "web":
            sub.add_argument("--port", type=int, default=8765)
    sim = commands.add_parser("sim", help="启动隔离微信模拟器，不连接微信，默认离线")
    sim.add_argument("--llm", action="store_true", help="用配置的云模型处理模拟问题与演示资料，产生模型用量")
    sim.add_argument("--provider", choices=[*PROVIDERS, "custom"], help="选择云端供应商，需配合 --llm")
    sim.add_argument("--port", type=int, default=8767)
    sim.add_argument("--windows", action="store_true", help="打开独立的 Mac 模拟微信和抓取控制台")
    mirror_cmd = commands.add_parser(
        "mirror",
        help="真机镜像模拟模式：只读抓取真实微信消息同步至模拟微信，所有自动回复仅落在模拟机（零风控）",
    )
    mirror_cmd.add_argument("--llm", action="store_true", help="使用配置的云端大模型生成模拟回复")
    mirror_cmd.add_argument("--provider", choices=[*PROVIDERS, "custom"], help="选择云端供应商，需配合 --llm")
    mirror_cmd.add_argument("--port", type=int, default=8770)
    mirror_cmd.add_argument("--windows", action="store_true", help="打开独立的 Mac 模拟微信和镜像控制台")
    commands.add_parser("doctor", help="只检查环境与权限，不截图")
    live = commands.add_parser("watch", help="真实微信窗口轮询，默认只生成草稿")
    live.add_argument("--send", action="store_true", help="真实发送，需 AGENT_ALLOW_SEND=1")
    live.add_argument("--switch", action="store_true", help="允许点击白名单新增未读，会影响已读状态")
    live.add_argument("--once", action="store_true", help="仅检查首帧识别，不切换或回复")
    live.add_argument("--ui", action="store_true", help="同时启动本机白名单热管理页（无需重启即时生效）")
    live.add_argument("--ui-port", type=int, default=8769, help="白名单热管理页端口，默认 8769")
    live.add_argument("--provider", choices=[*PROVIDERS, "custom"], help="选择云端模型供应商（默认读 .env 配置）")
    allow_cmd = commands.add_parser("allow", help="无需重启，动态将私聊联系人加入白名单（无参数时查看当前列表）")
    allow_cmd.add_argument("names", nargs="*", help="私聊完整备注名")
    deny_cmd = commands.add_parser("deny", help="无需重启，动态将联系人移出白名单")
    deny_cmd.add_argument("names", nargs="+", help="私聊完整备注名")
    contacts_cmd = commands.add_parser("contacts", help="打开本机白名单热管理网页（可与运行中的 watch 实时联动）")
    contacts_cmd.add_argument("--port", type=int, default=8769)
    forget = commands.add_parser("forget", help="清除指定私聊在本助手中的本地记忆")
    forget.add_argument("name")
    imp = commands.add_parser("import", help="将 .docx / .pdf / .txt / .md 文档整理为标准知识库 JSON")
    imp.add_argument("files", nargs="+", help="要导入的文档路径（支持 .docx / .pdf / .txt / .md / .json）")
    imp.add_argument("--out", default="private/knowledge.json", help="输出知识库 JSON 路径")
    imp.add_argument("--replace", action="store_true", help="覆盖目标文件，默认追加合并")
    imp.add_argument("--llm", action="store_true", help="使用云端大模型智能拆解为标准知识条目")
    imp.add_argument("--provider", choices=[*PROVIDERS, "custom"], help="选择云端供应商，需配合 --llm")
    mcp_cmd = commands.add_parser(
        "mcp",
        help="启动标准 MCP 服务（stdio / Streamable HTTP），供 Claude / Cursor / Antigravity 等外部 AI 工具调用",
    )
    mcp_cmd.add_argument("--transport", choices=["stdio", "http"], default="stdio", help="传输模式，默认 stdio")
    mcp_cmd.add_argument("--port", type=int, default=8771, help="HTTP 传输模式端口（仅绑定 127.0.0.1），默认 8771")
    mcp_cmd.add_argument("--llm", action="store_true", help="启用云端大模型生成回复与智能导入知识库")
    mcp_cmd.add_argument("--provider", choices=[*PROVIDERS, "custom"], help="选择云端供应商，需配合 --llm")
    mcp_cmd.add_argument("--allow-send", action="store_true", help="允许 send_wechat_reply 在 dry_run=false 时真实发送")
    mcp_cmd.add_argument("--mirror-url", default="", help="可选：连接运行中的镜像服务地址，如 http://127.0.0.1:8770")
    mcp_cmd.add_argument("--token", default="", help="HTTP 模式可选 Bearer 鉴权令牌（默认读 AGENT_MCP_TOKEN）")
    idx = commands.add_parser("index-knowledge", help="为现有知识库生成语义检索缓存")
    index_source = idx.add_mutually_exclusive_group()
    index_source.add_argument("--demo", action="store_true", help="索引内置的演示知识库")
    index_source.add_argument("--file", help="指定知识库 JSON，默认读 AGENT_KNOWLEDGE")
    args = parser.parse_args()
    if getattr(args, "provider", None):
        if args.command != "watch" and not args.llm:
            parser.error("--provider 需要同时指定 --llm")
        os.environ["AGENT_PROVIDER"] = args.provider
    os.umask(0o077)
    if args.command == "mcp":
        from src.agent.mcp_server import ZhihuiMCPServer, mcp_http_app

        cfg = Settings.load(demo=False)
        model = LanguageModel(cfg) if args.llm else None
        server = ZhihuiMCPServer(
            cfg,
            model=model,
            allow_send=args.allow_send,
            mirror_url=args.mirror_url,
        )
        try:
            if args.transport == "http":
                import uvicorn

                token = args.token or os.getenv("AGENT_MCP_TOKEN", "")
                print(
                    f"知回 MCP 服务（Streamable HTTP） http://127.0.0.1:{args.port}/mcp"
                    + (" · 已启用 Bearer 鉴权" if token else ""),
                    flush=True,
                )
                uvicorn.run(mcp_http_app(server, token=token), host="127.0.0.1", port=args.port, access_log=False)
            else:
                server.serve_stdio()
        finally:
            server.close()
        return
    if args.command == "mirror":
        from src.agent.desktop import check, live_whitelist
        from src.agent.mirror import MirrorBridge

        cfg = Settings.load(demo=False)
        check(cfg, control=False, allow_empty_contacts=True)
        if not os.getenv("DASHSCOPE_API_KEY"):
            raise ValueError("真机镜像需要配置 DASHSCOPE_API_KEY 用于只读识别微信截图。请在 .env 配置后重试。")
        model = LanguageModel(cfg) if args.llm else None
        bridge = MirrorBridge(cfg, whitelist=live_whitelist(cfg), model=model)
        print(
            "真机镜像模拟模式 · 仅只读抓取真实微信，绝不操作真机或发送消息；所有自动回复仅出现在模拟微信窗口。",
            flush=True,
        )
        bridge.start()
        try:
            if args.windows:
                from src.agent.native import launch

                launch(llm=args.llm, mirror=bridge)
            else:
                import uvicorn

                from src.agent.simulator import simulator_app

                print(
                    f"模拟微信（真机镜像） http://127.0.0.1:{args.port}/\n镜像控制台 http://127.0.0.1:{args.port}/control",
                    flush=True,
                )
                uvicorn.run(
                    simulator_app(llm=args.llm, mirror=bridge),
                    host="127.0.0.1",
                    port=args.port,
                    access_log=False,
                    ws="websockets-sansio",
                    ws_max_size=524288,
                )
        finally:
            bridge.stop()
        return
    if args.command == "sim":
        if args.llm:
            print("云端模拟模式 · 来信、当前会话上下文与示例资料将提交给配置的模型，请勿输入隐私数据。", flush=True)
        if args.windows:
            from src.agent.native import launch

            launch(llm=args.llm)
            return
        import uvicorn

        from src.agent.simulator import simulator_app

        print(f"模拟微信 http://127.0.0.1:{args.port}/\n抓取控制台 http://127.0.0.1:{args.port}/control", flush=True)
        uvicorn.run(
            simulator_app(llm=args.llm),
            host="127.0.0.1",
            port=args.port,
            access_log=False,
            ws="websockets-sansio",
            ws_max_size=524288,
        )
        return
    simulated = args.command in (None, "web", "demo")
    cfg = Settings.load(demo=simulated)
    if simulated:
        llm = getattr(args, "llm", False)
        agent = Agent(cfg, Memory(":memory:"), LanguageModel(cfg) if llm else offline)
        if isinstance(agent.generate, LanguageModel):
            agent.generate.index_knowledge(agent.rows)
        try:
            if args.command == "web":
                import uvicorn

                from src.agent.server import app_for

                print(f"本地调试台 http://127.0.0.1:{args.port} · 不会操作微信", flush=True)
                uvicorn.run(app_for(agent, llm), host="127.0.0.1", port=args.port, access_log=False)
            else:
                demo(agent, llm)
        finally:
            agent.memory.db.close()
    elif args.command == "index-knowledge":
        from pathlib import Path

        from src.agent.embeddings import KnowledgeEmbeddings
        from src.agent.knowledge import knowledge as load_knowledge

        index = KnowledgeEmbeddings.from_settings(cfg)
        path = ROOT / "config" / "agent_demo.json" if args.demo else (Path(args.file).expanduser() if args.file else cfg.knowledge)
        if index is None:
            parser.error("请在 .env 启用 AGENT_EMBEDDING_ENABLED 并配置 AGENT_EMBEDDING_MODEL 和百炼密钥")
        if path is None:
            parser.error("请使用 --demo、--file 或配置 AGENT_KNOWLEDGE")
        rows = load_knowledge(path)
        try:
            indexed = index.index(rows)
        except Exception as exc:
            raise SystemExit(f"向量索引失败（{type(exc).__name__}），请检查百炼配置或网络") from None
        print(f"已为 {indexed} 条新增或变更的知识生成向量。", flush=True)
    elif args.command == "import":
        import json
        from pathlib import Path

        from src.agent.ingest import extract_file, merge_rows, structure_offline, structure_with_llm
        from src.agent.knowledge import knowledge as load_knowledge

        out_path = Path(args.out)
        if not out_path.is_absolute():
            out_path = ROOT / out_path
        current = [] if args.replace or not out_path.exists() else load_knowledge(out_path)
        model = LanguageModel(cfg) if args.llm else None
        existing = {r["title"] for r in current}
        collected = []
        for raw_file in args.files:
            src = Path(raw_file).expanduser()
            if not src.exists():
                raise ValueError(f"找不到文件：{src}")
            text, direct = extract_file(src.name, src.read_bytes(), preserve_structure=model is not None)
            parsed = (
                direct
                if direct is not None
                else (
                    structure_with_llm(text, model, existing_titles=existing)
                    if model
                    else structure_offline(text, existing_titles=existing)
                )
            )
            for row in parsed:
                existing.add(row["title"])
                collected.append(row)
            print(f"已解析 {src.name}：{len(parsed)} 条", flush=True)
        merged, stats = merge_rows(current, collected, mode="replace" if args.replace else "append")
        out_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        out_path.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(
            f"已写入 {out_path}（新增 {stats['added']} 条，更新 {stats['updated']} 条，共 {stats['total']} 条）。",
            flush=True,
        )
        if model is not None and model.knowledge_embeddings is not None:
            from src.agent.embeddings import refresh_embeddings

            refresh_embeddings(model.knowledge_embeddings, merged)
    elif args.command in ("allow", "deny", "contacts"):
        from src.agent.whitelist import WhitelistStore

        store = WhitelistStore(ROOT / "data" / "agent" / "whitelist.json", seed=cfg.contacts)
        if args.command == "contacts":
            import uvicorn

            from src.agent.whitelist_ui import whitelist_app

            print(f"白名单热管理台 http://127.0.0.1:{args.port} · 修改无需重启 watch 即时生效", flush=True)
            uvicorn.run(whitelist_app(store), host="127.0.0.1", port=args.port, access_log=False)
        elif args.command == "allow":
            if not args.names:
                snap = store.snapshot()
                print("当前白名单：", "、".join(snap["contacts"]) if snap["contacts"] else "（空）")
                if snap["candidates"]:
                    print("近期白名单外私聊：", "、".join(c["name"] for c in snap["candidates"]))
            else:
                for name in args.names:
                    res = store.add(name)
                    print(("已加入白名单（即时生效）：" if res["added"] else "已在白名单中：") + res["name"])
        else:
            for name in args.names:
                res = store.remove(name)
                print(("已移出白名单（即时生效）：" if res["removed"] else "不在白名单中：") + res["name"])
    elif args.command == "forget":
        import fcntl

        base = ROOT / "data" / "agent"
        base.mkdir(parents=True, exist_ok=True)
        with (base / "watch.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError("请先停止 watch") from None
            for path in (base / "preview.db", base / "live.db"):
                if path.exists():
                    memory = Memory(path)
                    memory.clear(args.name)
                    memory.db.close()
        print("已清除此联系人的助手记忆。")
    else:
        from src.agent.desktop import check, watch

        if args.command == "doctor":
            check(cfg)
        else:
            if args.once and (args.switch or args.send):
                parser.error("--once 不可与 --send 或 --switch 组合")
            watch(cfg, send=args.send, switch=args.switch, once=args.once, ui=args.ui, ui_port=args.ui_port)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, ModelError, OSError) as exc:
        raise SystemExit(str(exc)) from None
    except KeyboardInterrupt:
        print("\n已停止。")
