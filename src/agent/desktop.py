"""macOS-only glue for the pinned WeChat Mac RPA perception and action modules."""

import ctypes
import fcntl
import json
import logging
import os
import platform
import plistlib
import tempfile
import threading
import time
from dataclasses import replace
from pathlib import Path

import Quartz
from wechat_reader.capture_lease import CaptureBusy, CaptureLease
from wechat_reader.perception.smart_pipeline import QWEN_SYSTEM_PROMPT, _QwenAPIClient

from src.action.chat_list_clicker import ChatListClicker
from src.action.chat_title import _title_area
from src.action.system_automation import MacOSSystemAutomation
from src.layout.profile import PROFILE_WECHAT_MAC_1760X1280
from src.perception.bot_pipeline import BotLayoutParser, BotPerceptionPipeline

from .engine import Agent, LanguageModel, ModelError
from .memory import Memory
from .monitor import Monitor
from .sender import PrivateSender
from .settings import ROOT
from .whitelist import WhitelistStore, matches_whitelist


def detect_divider_x(image_path: str) -> tuple[int, int, int | None]:
    """Detect the real vertical split line between WeChat's chat list and chat pane on any window size."""
    from PIL import Image

    with Image.open(image_path) as raw:
        width, height = raw.size
        header_h = max(36, min(104, int(height * 0.075)))
        header = raw.crop((0, 0, width, header_h)).convert("L")
    area = _title_area(header)
    if area is None:
        return width, height, None
    # _title_area crops (divider_x + 2, 0, int(width * 0.80), header_h)
    divider_x = int(width * 0.80) - area.width - 2
    if int(width * 0.16) <= divider_x <= int(width * 0.52):
        return width, height, divider_x
    return width, height, None


class AdaptiveLayoutParser(BotLayoutParser):
    """Auto-adapt sidebar boundary and header/input zones to arbitrary resized WeChat windows."""

    def _parse_chat_list(self, left_elements, image_path: str = ""):
        rows = super()._parse_chat_list(left_elements, image_path)
        if not rows or not image_path:
            return rows
        import numpy as np
        from PIL import Image
        from scipy import ndimage

        try:
            with Image.open(image_path) as image:
                strip = image.crop((0, 0, self._scaled_left_boundary, image.height))
                r, g, b = np.asarray(strip.convert("RGB"), dtype=np.int16).transpose(2, 0, 1)
            labels, _ = ndimage.label((r > 195) & (r - g > 45) & (r - b > 45))
            regions = ndimage.find_objects(labels)
            h_img, w_img = labels.shape
            for row in rows:
                if row.unread_count:
                    continue
                x, y = row.rect.x, row.rect.y
                y1, y2 = max(0, y - 28), min(h_img, y + 20)
                x1, x2 = max(0, x - 56), min(w_img, x + 6)
                if y1 >= y2 or x1 >= x2:
                    continue
                corner = labels[y1:y2, x1:x2]
                for label, pixels in zip(*np.unique(corner, return_counts=True)):
                    if label and pixels >= 20:
                        ys, xs = regions[label - 1]
                        if xs.stop - xs.start <= 56 and ys.stop - ys.start <= 48:
                            row.unread_count = "1"
                            break
        except Exception:
            pass
        return rows

    def parse(self, elements, image_path: str):
        base = self.profile
        try:
            width, height, divider_x = detect_divider_x(image_path)
            if divider_x is not None and width > 0 and height > 0:
                title_h = max(44, min(140, int(height * 0.068)))
                input_h = max(110, min(320, int(height * 0.21)))
                self.profile = replace(
                    base,
                    window_width=width,
                    window_height=height,
                    left_boundary=divider_x,
                    chat_list_x_max=max(1, int(divider_x * 0.78)),
                    title_y_max=title_h,
                    input_y_min=max(title_h + 100, height - input_h),
                )
            return super().parse(elements, image_path)
        finally:
            self.profile = base


class AdaptivePerceptionPipeline(BotPerceptionPipeline):
    """Perception pipeline tuned for arbitrary resized macOS WeChat 4.x windows (light & dark)."""

    MIN_WINDOW_WIDTH = 500
    MIN_WINDOW_HEIGHT = 460

    def _check_pixel_diff(self, prev_path: str, curr_path: str, region: tuple) -> float:
        """Detect even subtle light-mode bubbles (#FFFFFF on #F5F5F5 -> diff=10) without extra idle calls."""
        import numpy as np
        from PIL import Image

        try:
            prev = np.array(Image.open(prev_path).convert("RGB"), dtype=np.int16)
            curr = np.array(Image.open(curr_path).convert("RGB"), dtype=np.int16)
        except Exception:
            return 1.0
        if prev.shape != curr.shape:
            return 1.0
        h, w = curr.shape[:2]
        x1, y1, x2, y2 = region
        sl = (slice(int(y1 * h), int(y2 * h)), slice(int(x1 * w), int(x2 * w)))
        diff = np.abs(curr[sl] - prev[sl])
        # Threshold > 6 catches light-mode #FFFFFF incoming bubbles on #F5F5F5 canvas (diff=10)
        return float(np.mean(np.any(diff > 6, axis=2)))

    def recheck_frame(self):
        """Fast pre-submit recheck: reuse verified last frame when pixels above composer are completely unchanged."""
        last_shot = getattr(self, "_last_screenshot", None)
        last_frame = getattr(self, "_last_perception", None)
        if last_shot and last_shot.exists() and last_frame and last_frame.messages:
            try:
                cap = self.capture.capture()
                if (
                    cap
                    and cap.window_rect.width >= self.MIN_WINDOW_WIDTH
                    and cap.window_rect.height >= self.MIN_WINDOW_HEIGHT
                ):
                    curr_hash = self._compute_hash(cap.image_path)
                    if curr_hash == self._last_hash:
                        return replace(last_frame, screenshot_path=cap.image_path, window_rect=cap.window_rect)
                    # Check title bar + full chat message area (y < 0.78) for any chat switch or new bubble
                    pane_diff = self._check_pixel_diff(str(last_shot), cap.image_path, (0.25, 0.0, 1.0, 0.78))
                    if pane_diff < 0.00015:
                        return replace(last_frame, screenshot_path=cap.image_path, window_rect=cap.window_rect)
            except Exception:
                pass
        prev = self.always_use_api
        self.always_use_api = True
        try:
            return self.perceive()
        finally:
            self.always_use_api = prev


def build_adaptive_reader(cfg) -> BotPerceptionPipeline:
    """Create a perception pipeline that automatically adapts to any usable resized WeChat window."""
    reader = AdaptivePerceptionPipeline(
        profile(cfg.layout),
        pixel_diff_threshold=0.0002,
        # Focus message diff above the bottom composer (~y<0.78) so blinking carets don't trigger idle API calls
        message_region=(0.30, 0.08, 0.98, 0.78),
        chat_list_region=(0.0, 0.0, 0.35, 1.0),
    )
    reader._api_client = VisionClient(cfg)
    if not cfg.layout:
        reader.layout = AdaptiveLayoutParser(reader.layout.profile)
    # Allow compact Mac WeChat 4.x windows down to 500x460 while still rejecting the ~280x380 login QR window.
    reader.MIN_WINDOW_WIDTH = 500
    reader.MIN_WINDOW_HEIGHT = 460
    if hasattr(reader, "capture"):
        reader.capture.min_effective_width = 500
        reader.capture.min_effective_height = 460
    return reader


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


def live_whitelist(cfg) -> WhitelistStore:
    return WhitelistStore(ROOT / "data" / "agent" / "whitelist.json", seed=cfg.contacts)


def check(cfg, control=False, *, allow_empty_contacts=False):
    info = Path("/Applications/WeChat.app/Contents/Info.plist")
    version = (
        plistlib.loads(info.read_bytes())["CFBundleShortVersionString"] if info.exists() else "未在 /Applications 找到"
    )
    access = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
    access.AXIsProcessTrusted.restype = ctypes.c_bool
    wl_path = ROOT / "data" / "agent" / "whitelist.json"
    has_contacts = bool(cfg.contacts) or (wl_path.exists() and bool(WhitelistStore(wl_path).current()))
    checks = {
        "屏幕录制权限": bool(Quartz.CGPreflightScreenCaptureAccess()),
        "DASHSCOPE_API_KEY": bool(os.getenv("DASHSCOPE_API_KEY")),
        "回复模型密钥": bool(cfg.key),
        "AGENT_CONTACTS 白名单（或热白名单）": has_contacts or allow_empty_contacts,
        "辅助功能 / 系统与App保护覆盖（发送或切换时需要）": access.AXIsProcessTrusted(),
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


def _record_non_whitelist(frame, contacts, store: WhitelistStore):
    if not frame or frame.is_service_account_list:
        return
    if frame.chat_name and not frame.is_group and not matches_whitelist(frame.chat_name, contacts):
        preview = frame.messages[-1].text if frame.messages else ""
        if store.note_candidate(frame.chat_name, preview):
            print(
                f'白名单外私聊「{frame.chat_name}」· 执行 run_agent.py allow "{frame.chat_name}" 或在管理台一键放行即可即时生效',
                flush=True,
            )
    for row in frame.chat_list_items:
        unread = str(row.unread_count)
        if row.nickname and not matches_whitelist(row.nickname, contacts) and unread.isdecimal() and int(unread) > 0:
            if store.note_candidate(row.nickname, row.last_message_preview or f"{unread} 条未读"):
                print(
                    f'白名单外新未读「{row.nickname}」· 执行 run_agent.py allow "{row.nickname}" 或在管理台一键放行即可即时生效',
                    flush=True,
                )


def watch(cfg, *, send, switch, once, ui=False, ui_port=8769):
    if send and not cfg.allow_send:
        raise ValueError("真实发送需同时配置 AGENT_ALLOW_SEND=1 并传入 --send")
    if not check(cfg, send or switch, allow_empty_contacts=ui):
        raise ValueError("请先补齐上方配置与权限。未读取微信。")
    # Avoid leaking upstream debug output (message bodies, HTTP exceptions, clipboard values).
    logging.disable(logging.WARNING)
    logging.getLogger("wechat_reader").setLevel(logging.CRITICAL)
    base = ROOT / "data" / "agent"
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    store = live_whitelist(cfg)
    ui_server = None
    if ui:
        import uvicorn

        from .whitelist_ui import whitelist_app

        ui_server = uvicorn.Server(
            uvicorn.Config(whitelist_app(store), host="127.0.0.1", port=ui_port, access_log=False, log_level="warning")
        )
        threading.Thread(target=ui_server.run, daemon=True).start()
        print(f"白名单热管理台 http://127.0.0.1:{ui_port} · 无需重启即时生效", flush=True)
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
            reader = build_adaptive_reader(cfg)
            controls = DesktopControls()

            def refresh():
                if hasattr(reader, "recheck_frame"):
                    return reader.recheck_frame()
                reader.always_use_api = True
                try:
                    return reader.perceive()
                finally:
                    reader.always_use_api = False

            def select(frame, row):
                return ChatListClicker(frame.window_rect, frame.scale_factor, automation=controls).click_item(row)

            live_cfg = replace(cfg, contacts=store.current())
            agent = Agent(live_cfg, memory, LanguageModel(live_cfg))
            monitor = Monitor(
                agent,
                refresh=refresh,
                sender=PrivateSender(automation=controls) if send else None,
                switch=select if switch else None,
            )
            print(
                "已启用真实发送" if send else "仅生成草稿，不会发送",
                f"· 白名单 {len(agent.cfg.contacts)} 人 · 首帧只建立基线 · Ctrl+C 退出",
                flush=True,
            )
            running = False
            failures = 0
            while True:
                force_refresh = False
                latest_contacts = store.current()
                if latest_contacts != agent.cfg.contacts:
                    agent.cfg = replace(agent.cfg, contacts=latest_contacts)
                    print(
                        "白名单已热更新：",
                        "、".join(sorted(latest_contacts)) if latest_contacts else "（空）",
                        flush=True,
                    )
                try:
                    with CaptureLease():
                        frame = reader.perceive()
                        _record_non_whitelist(frame, agent.cfg.contacts, store)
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
            if ui_server is not None:
                ui_server.should_exit = True
            tempfile.tempdir = previous_temp
            memory.db.close()
