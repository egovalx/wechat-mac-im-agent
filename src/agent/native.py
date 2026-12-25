"""Launch the local-only simulator in two independent AppKit windows."""

import socket
import subprocess
import threading
import time

import uvicorn

from .settings import ROOT
from .simulator import simulator_app


def launch(verify=False, *, llm=False, mirror=None):
    source = ROOT / "scripts/simulator.swift"
    folder = ROOT / "data/bin"
    folder.mkdir(parents=True, exist_ok=True)
    app = folder / "zhihui-simulator"
    if not app.exists() or app.stat().st_mtime < source.stat().st_mtime:
        print("正在构建本机窗口…", flush=True)
        subprocess.run(["swiftc", "-swift-version", "5", str(source), "-o", str(app)], check=True)
    # Bind a new private port first so the native app cannot attach to a different server.
    config = uvicorn.Config(
        simulator_app(llm=llm, mirror=mirror),
        ws="websockets-sansio",
        ws_max_size=524288,
        access_log=False,
        log_level="warning",
    )
    server = uvicorn.Server(config)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.05)
            else:
                raise RuntimeError("模拟服务启动超时")
            subprocess.run([str(app), str(port), *(["--verify"] if verify else [])], check=True)
        finally:
            server.should_exit = True
            thread.join(timeout=3)
