"""macOS-only glue for the pinned WeChat Mac RPA perception and action modules."""

import ctypes
import fcntl
import json
import logging
import os
import platform
import plistlib
import tempfile
import time
from dataclasses import replace
from pathlib import Path

import Quartz
from wechat_reader.capture_lease import CaptureBusy, CaptureLease
from wechat_reader.perception.smart_pipeline import QWEN_SYSTEM_PROMPT, _QwenAPIClient

from src.action.chat_list_clicker import ChatListClicker
from src.action.message_sender import TARGET_MISMATCH, WeChatMessageSender
from src.action.system_automation import MacOSSystemAutomation
from src.layout.profile import PROFILE_WECHAT_MAC_1760X1280
from src.perception.bot_pipeline import BotPerceptionPipeline

from .engine import Agent, LanguageModel, ModelError
from .memory import Memory
from .monitor import Monitor
from .settings import ROOT


def profile(path):
    default = PROFILE_WECHAT_MAC_1760X1280
    if not path:
        return default
    changes = json.loads(path.read_text("utf-8"))
    dimensions = ("window_width", "window_height", "left_boundary", "chat_list_x_max", "title_y_max", "input_y_min")
    if not isinstance(changes, dict) or any(
        k not in dimensions or type(v) is not int or v < 1 for k, v in changes.items()
    ):
        raise ValueError(f"布局仅接受正整数参数 {dimensions}")
    result = replace(default, name=path.stem, **changes)
    if not (
        result.chat_list_x_max < result.left_boundary < result.window_width
        and result.title_y_max < result.input_y_min < result.window_height
    ):
        raise ValueError("布局边界超出窗口")
    return result


def check(cfg, control=False):
    info = Path("/Applications/WeChat.app/Contents/Info.plist")
    version = (
        plistlib.loads(info.read_bytes())["CFBundleShortVersionString"] if info.exists() else "未在 /Applications 找到"
    )
    access = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
    access.AXIsProcessTrusted.restype = ctypes.c_bool
    checks = {
        "屏幕录制权限": bool(Quartz.CGPreflightScreenCaptureAccess()),
        "DASHSCOPE_API_KEY": bool(os.getenv("DASHSCOPE_API_KEY")),
        "回复模型密钥": bool(cfg.key),
        "AGENT_CONTACTS 白名单": bool(cfg.contacts),
        "辅助功能权限（发送或切换时需要）": access.AXIsProcessTrusted(),
    }
    print(f"macOS {platform.mac_ver()[0]} · 微信 {version} · 布局 {profile(cfg.layout).name}")
    for label, ok in checks.items():
        print("✓" if ok else "–", label)
    print("发送开关", "可通过 --send 启用" if cfg.allow_send else "关闭")
    return all(value for label, value in checks.items() if control or not label.startswith("辅助功能"))


class VisionClient(_QwenAPIClient):
    """Use the upstream screenshot schema and decoder with a configurable output budget."""

    def __init__(self, cfg):
        super().__init__(model=cfg.ocr_model)
        self.limit = cfg.ocr_tokens
        self._client = self._client.with_options(timeout=cfg.timeout, max_retries=1)

    def recognize_with_debug(self, image_path):
        encoded = self._image_to_base64(image_path)
        response = self._client.chat.completions.create(
            model=self.model,
            temperature=0,
            max_tokens=self.limit,
            extra_body={"enable_thinking": False},
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": QWEN_SYSTEM_PROMPT},
                        {"type": "image_url", "image_url": {"url": "data:image/png;base64," + encoded}},
                    ],
                }
            ],
        )
        item = response.choices[0]
        if item.finish_reason != "stop":
            raise ValueError("截图识别输出不完整")
        raw = item.message.content or ""
        frame = self._extract_json(raw)
        if not frame.get("chat_name") or not isinstance(frame.get("messages"), list):
            raise ValueError("未识别到完整聊天窗口")
        # The upstream converter maps unknown senders to OTHER. Preserve ambiguity
        # so a misread direction cannot accidentally make our own bubble actionable.
        for message in frame["messages"]:
            if message.get("sender") not in {"自己", "对方"}:
                message["type"] = "unknown"
        return frame, QWEN_SYSTEM_PROMPT, raw, ""


class PrivateSender(WeChatMessageSender):
    """The personal assistant requires an exact private title even at paste/Return time."""

    def _require_target(self, chat_name):
        if not chat_name or self._read_chat_title() != chat_name:
            raise RuntimeError(TARGET_MISMATCH)

    def _focus_input(self):
        rc, error = super()._focus_input()
        if rc:
            return rc, error
        self._clear_clipboard()
        text, copied, read = self._verify()
        if copied or read or text:
            raise RuntimeError("输入框已有草稿或无法确认内容，停止粘贴")
        return 0, ""

    def _clear_input(self, chat_name):
        # Upstream normally deletes an unexpected draft and retries. Leave it for manual inspection.
        raise RuntimeError("输入内容与生成结果不一致，停止重试")


class DesktopControls(MacOSSystemAutomation):
    """Use the Quartz dependency already installed with the reader instead of requiring cliclick."""

    def click_at(self, x, y):
        from AppKit import NSWorkspace

        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        if app is None or app.bundleIdentifier() != "com.tencent.xinWeChat":
            return False
        ok, rect, _ = self.get_window_rect("WeChat")
        if not ok or not rect or not (rect.x < x < rect.x + rect.width and rect.y < y < rect.y + rect.height):
            return False
        for kind in (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp):
            event = Quartz.CGEventCreateMouseEvent(None, kind, (x, y), Quartz.kCGMouseButtonLeft)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
        return True


def watch(cfg, *, send, switch, once):
    if send and not cfg.allow_send:
        raise ValueError("真实发送需同时配置 AGENT_ALLOW_SEND=1 并传入 --send")
    if not check(cfg, send or switch):
        raise ValueError("请先补齐上方配置与权限。未读取微信。")
    # Avoid leaking upstream debug output (message bodies, HTTP exceptions, clipboard values).
    logging.disable(logging.WARNING)
    logging.getLogger("wechat_reader").setLevel(logging.CRITICAL)
    base = ROOT / "data" / "agent"
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (base / "watch.lock").open("a") as lock, tempfile.TemporaryDirectory(dir=base) as scratch:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("已有个人助手运行中") from None
        # The pinned reader writes into tempfile.gettempdir(). Isolate and remove session captures.
        previous_temp = tempfile.tempdir
        tempfile.tempdir = scratch
        memory = Memory(base / ("live.db" if send else "preview.db"))
        try:
            reader = BotPerceptionPipeline(profile(cfg.layout))
            reader._api_client = VisionClient(cfg)
            controls = DesktopControls()

            def refresh():
                reader.always_use_api = True
                try:
                    return reader.perceive()
                finally:
                    reader.always_use_api = False

            def select(frame, row):
                return ChatListClicker(frame.window_rect, frame.scale_factor, automation=controls).click_item(row)

            monitor = Monitor(
                Agent(cfg, memory, LanguageModel(cfg)),
                refresh=refresh,
                sender=PrivateSender(automation=controls) if send else None,
                switch=select if switch else None,
            )
            print("已启用真实发送" if send else "仅生成草稿，不会发送", "· 首帧只建立基线 · Ctrl+C 退出", flush=True)
            running = False
            failures = 0
            while True:
                force_refresh = False
                try:
                    with CaptureLease():
                        frame = reader.perceive()
                        result = monitor.step(frame)
                        force_refresh = result.status in {"stale", "switch"} or (
                            switch and result.status in {"draft", "blocked", "review", "confirmed"}
                        )
                        if frame is not None and not running:
                            print("微信窗口读取成功，等待新的私聊消息。", flush=True)
                            running = True
                        if result.status != "idle":
                            print(
                                result.status,
                                result.intent,
                                result.reply if result.status == "draft" else "",
                                flush=True,
                            )
                        failures = failures + 1 if result.status == "error" else 0
                except CaptureBusy:
                    print("微信窗口由其他任务占用，稍后重试。", flush=True)
                    failures += 1
                except ModelError as exc:
                    print(str(exc), flush=True)
                    failures += 1
                except Exception as exc:
                    print(f"本轮已停止（{type(exc).__name__}），请检查微信窗口、权限及模型配置。", flush=True)
                    failures += 1
                finally:
                    reader.always_use_api = failures > 0 or force_refresh
                    for image in Path(scratch).glob("wechat_capture_*.png"):
                        if image != reader._last_screenshot:
                            image.unlink(missing_ok=True)
                if once:
                    if failures:
                        raise ValueError("单次检测未成功")
                    return
                time.sleep(min(cfg.interval * 2 ** min(failures, 4), max(30, cfg.interval)))
        finally:
            tempfile.tempdir = previous_temp
            memory.db.close()
