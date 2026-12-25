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
    commands.add_parser("doctor", help="只检查环境与权限，不截图")
    live = commands.add_parser("watch", help="真实微信窗口轮询，默认只生成草稿")
    live.add_argument("--send", action="store_true", help="真实发送，需 AGENT_ALLOW_SEND=1")
    live.add_argument("--switch", action="store_true", help="允许点击白名单新增未读，会影响已读状态")
    live.add_argument("--once", action="store_true", help="仅检查首帧识别，不切换或回复")
    forget = commands.add_parser("forget", help="清除指定私聊在本助手中的本地记忆")
    forget.add_argument("name")
    args = parser.parse_args()
    if getattr(args, "provider", None):
        if not args.llm:
            parser.error("--provider 需要同时指定 --llm")
        os.environ["AGENT_PROVIDER"] = args.provider
    os.umask(0o077)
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
            watch(cfg, send=args.send, switch=args.switch, once=args.once)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, ModelError, OSError) as exc:
        raise SystemExit(str(exc)) from None
    except KeyboardInterrupt:
        print("\n已停止。")
