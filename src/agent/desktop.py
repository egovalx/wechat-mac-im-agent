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
    """Auto-adapt sidebar boundary, 1x/2x scaling, and red-dot badge detection to any WeChat window."""

    def _parse_chat_list(self, left_elements, image_path: str = ""):
        import re

        import numpy as np
        from PIL import Image
        from scipy import ndimage
        from src.models.base import ChatListItem, Rect

        divider_x = getattr(self, "_scaled_left_boundary", self.profile.left_boundary)
        header_h = getattr(self, "_scaled_title_y_max", self.profile.title_y_max)
        if divider_x <= 0 or not left_elements:
            return []

        # Scale-independent sidebar zones (works identically on 1x 733x640 and 2x Retina 1760x1280)
        # Left icon rail (~0..20%), avatar (~20..36%), nickname/preview (~28..80%), timestamp (~66..96%)
        nick_x_min = int(divider_x * 0.28)
        nick_x_max = int(divider_x * 0.80)
        ts_x_min = int(divider_x * 0.66)
        min_text_h = max(8, int(header_h * 0.16))
        group_y_gap = max(26, int(header_h * 0.72))

        ts_re = re.compile(r"^(?:昨天|前天|今天|星期[一二三四五六日天]|周[一二三四五六日天]|\d{1,2}[:：]\d{2}|\d{2,4}[/-]\d{1,2}(?:[/-]\d{1,2})?)$")
        elems = [e for e in left_elements if e.center.y > header_h and e.bbox.x < divider_x]
        elems.sort(key=lambda e: (e.center.y, e.bbox.x))
        if not elems:
            return []

        nick_col = []
        for e in elems:
            txt = e.text.strip()
            if not txt or e.bbox.height < min_text_h:
                continue
            if not (nick_x_min <= e.bbox.x <= nick_x_max):
                continue
            if e.bbox.x >= ts_x_min and ts_re.match(txt):
                continue
            # Exclude tiny pure-digit unread badges sitting on the avatar's right edge
            if txt.isdigit() and e.bbox.width < divider_x * 0.09 and e.bbox.x < divider_x * 0.44:
                continue
            nick_col.append(e)
        if not nick_col:
            return []

        nick_col.sort(key=lambda e: e.center.y)
        groups: list[list] = [[nick_col[0]]]
        for e in nick_col[1:]:
            if e.center.y - groups[-1][0].center.y < group_y_gap:
                groups[-1].append(e)
            else:
                groups.append([e])

        # Prepare pixel red-badge map once across the left sidebar strip
        labels = None
        regions = None
        h_img = w_img = 0
        if image_path:
            try:
                with Image.open(image_path) as image:
                    strip = image.crop((0, 0, min(divider_x, image.width), image.height))
                    r, g, b = np.asarray(strip.convert("RGB"), dtype=np.int16).transpose(2, 0, 1)
                labels, _ = ndimage.label((r > 190) & (r - g > 45) & (r - b > 45))
                regions = ndimage.find_objects(labels)
                h_img, w_img = labels.shape
            except Exception:
                labels = None

        scale_unit = max(1.0, header_h / 52.0)
        min_red_pixels = max(12, int(16 * scale_unit * scale_unit))
        max_badge_w = max(28, int(36 * scale_unit))
        max_badge_h = max(24, int(30 * scale_unit))

        blocked = {"订阅号", "服务号", "公众号"}
        items: list[ChatListItem] = []
        for grp in groups:
            grp.sort(key=lambda e: (e.center.y, e.bbox.x))
            top_el = grp[0]
            nickname = re.sub(r"\s+\d{1,2}[:：]\d{2}$", "", top_el.text.strip()).strip()
            nickname = re.sub(r"(?:昨天|今天)\s+\d{1,2}[:：]\d{2}$", "", nickname).strip()
            if not nickname or nickname in blocked:
                continue
            preview = grp[-1].text.strip() if len(grp) > 1 else ""

            # Find matching timestamp on the right side of the same row
            timestamp = ""
            for e in elems:
                if e.bbox.x >= ts_x_min and abs(e.center.y - top_el.center.y) <= group_y_gap * 0.65:
                    if ts_re.match(e.text.strip()):
                        timestamp = e.text.strip()
                        break

            # 1) OCR digit badge near avatar top-right corner
            unread_count = ""
            badge_x1 = max(0, top_el.bbox.x - int(divider_x * 0.24))
            badge_x2 = min(divider_x, top_el.bbox.x + int(divider_x * 0.04))
            badge_y1 = max(0, top_el.bbox.y - int(header_h * 0.35))
            badge_y2 = top_el.bbox.y + int(header_h * 0.45)
            for e in elems:
                txt = e.text.strip()
                if (
                    txt.isdigit()
                    and 0 < int(txt) <= 99
                    and badge_x1 <= e.center.x <= badge_x2
                    and badge_y1 <= e.center.y <= badge_y2
                    and e.bbox.width <= max_badge_w
                    and e.bbox.height <= max_badge_h
                ):
                    unread_count = txt
                    break

            # 2) Pixel red-dot / red-pill badge fallback in avatar top-right corner
            if not unread_count and labels is not None and regions is not None:
                ry1, ry2 = max(0, badge_y1), min(h_img, badge_y2)
                rx1, rx2 = max(0, badge_x1), min(w_img, badge_x2)
                if ry1 < ry2 and rx1 < rx2:
                    corner = labels[ry1:ry2, rx1:rx2]
                    for lbl, pixels in zip(*np.unique(corner, return_counts=True)):
                        if lbl and pixels >= min_red_pixels:
                            ys, xs = regions[lbl - 1]
                            if (xs.stop - xs.start) <= max_badge_w and (ys.stop - ys.start) <= max_badge_h:
                                unread_count = "1"
                                break

            min_x = min(e.bbox.x for e in grp)
            min_y = min(e.bbox.y for e in grp)
            max_x = max(e.bbox.x + e.bbox.width for e in grp)
            max_y = max(e.bbox.y + e.bbox.height for e in grp)
            items.append(
                ChatListItem(
                    nickname=nickname,
                    last_message_preview=preview,
                    unread_count=unread_count,
                    timestamp=timestamp,
                    rect=Rect(x=min_x, y=min_y, width=max(1, max_x - min_x), height=max(1, max_y - min_y)),
                )
            )
        return items

    def parse(self, elements, image_path: str):
        base = self.profile
        try:
            width, height, divider_x = detect_divider_x(image_path)
            if divider_x is not None and width > 0 and height > 0:
                title_h = max(44, min(140, int(height * 0.075)))
                input_h = max(110, min(320, int(height * 0.21)))
                self.profile = replace(
                    base,
                    window_width=width,
                    window_height=height,
                    left_boundary=divider_x,
                    chat_list_x_max=max(1, int(divider_x * 0.80)),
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

    def _merge_chat_list(self, local_chat_list, api_chat_list, window_rect=None):
        """Merge Vision API sidebar metadata without letting '0' wipe out locally detected red dots."""
        merged = super()._merge_chat_list(local_chat_list, api_chat_list, window_rect)
        by_y = {row.rect.y: row.unread_count for row in local_chat_list}
        fixed = []
        for row in merged:
            u = str(row.unread_count or "").strip()
            if (not u or u == "0") and by_y.get(row.rect.y):
                row = replace(row, unread_count=by_y[row.rect.y])
            fixed.append(row)
        return fixed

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

    def confirm_pending_local(self, chat_name: str, expected_reply: str):
        """Fast local Apple Vision OCR confirmation of our own just-sent green bubble (~0.6s, 0 cloud calls).
        Falls back (returns None) if another message arrived below it or anything looks ambiguous.
        """
        import difflib
        import re

        from src.models.base import ChatMessage, PerceptionResult, SenderType

        from .knowledge import compact
        from .whitelist import contact_key

        last_frame = getattr(self, "_last_perception", None)
        if not last_frame or not expected_reply:
            return None
        try:
            cap = self.capture.capture()
        except Exception:
            return None
        if (
            not cap
            or cap.window_rect.width < self.MIN_WINDOW_WIDTH
            or cap.window_rect.height < self.MIN_WINDOW_HEIGHT
        ):
            return None
        try:
            elements = self.ocr.recognize(cap.image_path)
            layout = self.layout.parse(elements, cap.image_path)
        except Exception:
            return None
        if not layout.chat_name or contact_key(layout.chat_name) != contact_key(chat_name):
            return None
        if not layout.self_bubbles:
            return None
        last_self = max(layout.self_bubbles, key=lambda r: r.y + r.height)
        bottom_y = last_self.y + last_self.height
        # Fail closed if any message text appears below our green bubble (possible concurrent incoming reply)
        if any(el.bbox.y > bottom_y + 8 for el in layout.message_candidates):
            return None
        inside = [
            el
            for el in layout.message_candidates
            if (last_self.x - 12 <= el.center.x <= last_self.x + last_self.width + 12)
            and (last_self.y - 8 <= el.center.y <= bottom_y + 8)
        ]
        if not inside:
            return None
        inside.sort(key=lambda e: (e.center.y, e.center.x))
        ocr_text = "".join(e.text for e in inside)

        def _alnum_cjk(val: str) -> str:
            return re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", compact(val))

        a, b = _alnum_cjk(ocr_text), _alnum_cjk(expected_reply)
        if not a or not b:
            return None
        if a != b and difflib.SequenceMatcher(None, a, b).ratio() < 0.78:
            return None

        scale = getattr(cap, "scale_factor", last_frame.scale_factor)
        new_msg = ChatMessage(
            text=expected_reply,
            sender="自己",
            sender_type=SenderType.SELF,
            chat_name=last_frame.chat_name,
        )
        confirmed = PerceptionResult(
            chat_name=last_frame.chat_name,
            messages=[*last_frame.messages, new_msg],
            chat_list_items=layout.chat_list_items or last_frame.chat_list_items,
            screenshot_path=cap.image_path,
            is_group=last_frame.is_group,
            window_rect=cap.window_rect,
            scale_factor=scale,
            debug_info={**(last_frame.debug_info or {}), "local_confirm": True},
            is_service_account_list=layout.is_service_account_list,
        )
        self._last_perception = confirmed
        self._last_perception_at = time.monotonic()
        self._last_screenshot = Path(cap.image_path)
        self._last_hash = self._compute_hash(cap.image_path)
        self._consecutive_low_diff = 0
        return confirmed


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
    """Use the upstream screenshot schema and decoder with resized JPEG uploads and bounded timeouts."""

    MAX_IMAGE_WIDTH = 1280

    def __init__(self, cfg):
        super().__init__(model=cfg.ocr_model)
        self.limit = cfg.ocr_tokens
        # Bound vision timeout so a stalled connection never blocks live reply for 40-50s
        self._client = self._client.with_options(timeout=min(cfg.timeout, 12), max_retries=0)

    @classmethod
    def _encode_for_vision(cls, image_path: str) -> tuple[str, str]:
        import base64
        import io
        from PIL import Image

        try:
            with Image.open(image_path) as im:
                rgb = im.convert("RGB")
                if rgb.width > cls.MAX_IMAGE_WIDTH:
                    new_h = max(1, int(round(rgb.height * (cls.MAX_IMAGE_WIDTH / rgb.width))))
                    rgb = rgb.resize((cls.MAX_IMAGE_WIDTH, new_h), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                rgb.save(buf, format="JPEG", quality=85)
                return "image/jpeg", base64.b64encode(buf.getvalue()).decode("ascii")
        except Exception:
            return "image/png", cls._image_to_base64(image_path)

    def recognize_with_debug(self, image_path):
        mime, encoded = self._encode_for_vision(image_path)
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
                        {"type": "image_url", "image_url": {"url": f"data:{mime};base64," + encoded}},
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
    """Use native Quartz/AppKit APIs already installed with the reader for low-latency WeChat control."""

    @staticmethod
    def _wechat_is_frontmost() -> bool:
        """微信是否在前台：NSWorkspace 报的不是微信时再看微信进程 isActive。

        实测（macOS + 豆包在前台时）：AppleScript「set frontmost to true」后 System Events 认为
        WeChat 已前台、微信 isActive=True，但 NSWorkspace.frontmostApplication() 仍返回豆包。
        以前 get_frontmost_app 判 True、click_at 却判 False，发送时报「focus 失败: 点击输入框失败」。
        """
        try:
            from AppKit import NSRunningApplication, NSWorkspace

            front = NSWorkspace.sharedWorkspace().frontmostApplication()
            if front is not None and front.bundleIdentifier() == "com.tencent.xinWeChat":
                return True
            apps = NSRunningApplication.runningApplicationsWithBundleIdentifier_("com.tencent.xinWeChat")
            return bool(apps and apps[0].isActive())
        except Exception:
            return False

    def get_frontmost_app(self, app_name: str) -> tuple[bool, str]:
        if app_name != "WeChat":
            return super().get_frontmost_app(app_name)
        if self._wechat_is_frontmost():
            return True, "WeChat"
        # 直接走 AppleScript 的 set frontmost（AppKit 的 activateWithOptions_ 在新版 macOS 后台进程里会被忽略，白等 0.35s）
        ok, info = super().get_frontmost_app(app_name)
        if ok or self._wechat_is_frontmost():
            return True, "WeChat"
        return ok, info

    def get_window_rect(self, app_name: str):
        if app_name != "WeChat":
            return super().get_window_rect(app_name)
        try:
            from AppKit import NSRunningApplication
            from src.models.base import Rect

            apps = NSRunningApplication.runningApplicationsWithBundleIdentifier_("com.tencent.xinWeChat")
            if apps:
                pid = apps[0].processIdentifier()
                windows = Quartz.CGWindowListCopyWindowInfo(
                    Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements,
                    Quartz.kCGNullWindowID,
                )
                best = None
                best_area = 0
                for win in windows or ():
                    if win.get("kCGWindowOwnerPID") != pid or win.get("kCGWindowLayer") != 0:
                        continue
                    b = win.get("kCGWindowBounds") or {}
                    w, h = int(b.get("Width", 0)), int(b.get("Height", 0))
                    if w >= 300 and h >= 200 and w * h > best_area:
                        best_area = w * h
                        best = Rect(x=int(b.get("X", 0)), y=int(b.get("Y", 0)), width=w, height=h)
                if best is not None:
                    return True, best, ""
        except Exception:
            pass
        return super().get_window_rect(app_name)

    def click_at(self, x, y):
        if not self._wechat_is_frontmost():
            return False
        ok, rect, _ = self.get_window_rect("WeChat")
        if not ok or not rect or not (rect.x < x < rect.x + rect.width and rect.y < y < rect.y + rect.height):
            return False
        Quartz.CGWarpMouseCursorPosition((x, y))
        Quartz.CGAssociateMouseAndMouseCursorPosition(True)
        moved = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, (x, y), Quartz.kCGMouseButtonLeft)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, moved)
        time.sleep(0.015)
        down = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventLeftMouseDown, (x, y), Quartz.kCGMouseButtonLeft)
        Quartz.CGEventSetIntegerValueField(down, Quartz.kCGMouseEventClickState, 1)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, down)
        time.sleep(0.025)
        up = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventLeftMouseUp, (x, y), Quartz.kCGMouseButtonLeft)
        Quartz.CGEventSetIntegerValueField(up, Quartz.kCGMouseEventClickState, 1)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, up)
        return True

    def drag_select(self, x1: int, y1: int, x2: int, y2: int, steps: int = 5) -> bool:
        """Select text by dragging inside WeChat's window (works even when Edit has no Select All and Cmd+A is dropped)."""
        if not self._wechat_is_frontmost():
            return False
        ok, rect, _ = self.get_window_rect("WeChat")
        if not ok or not rect:
            return False
        if not (rect.x < x1 < rect.x + rect.width and rect.y < y1 < rect.y + rect.height):
            return False
        x2 = max(int(rect.x + 2), min(int(rect.x + rect.width - 2), int(x2)))
        y2 = max(int(rect.y + 2), min(int(rect.y + rect.height - 2), int(y2)))
        Quartz.CGWarpMouseCursorPosition((x1, y1))
        Quartz.CGAssociateMouseAndMouseCursorPosition(True)
        moved = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, (x1, y1), Quartz.kCGMouseButtonLeft)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, moved)
        time.sleep(0.015)
        down = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventLeftMouseDown, (x1, y1), Quartz.kCGMouseButtonLeft)
        Quartz.CGEventSetIntegerValueField(down, Quartz.kCGMouseEventClickState, 1)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, down)
        time.sleep(0.025)
        n = max(2, steps)
        prev_x, prev_y = x1, y1
        for step in range(1, n + 1):
            frac = step / n
            nx = int(round(x1 + (x2 - x1) * frac))
            ny = int(round(y1 + (y2 - y1) * frac))
            drag = Quartz.CGEventCreateMouseEvent(
                None, Quartz.kCGEventLeftMouseDragged, (nx, ny), Quartz.kCGMouseButtonLeft
            )
            Quartz.CGEventSetIntegerValueField(drag, Quartz.kCGMouseEventDeltaX, nx - prev_x)
            Quartz.CGEventSetIntegerValueField(drag, Quartz.kCGMouseEventDeltaY, ny - prev_y)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, drag)
            prev_x, prev_y = nx, ny
            time.sleep(0.012)
        up = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventLeftMouseUp, (x2, y2), Quartz.kCGMouseButtonLeft)
        Quartz.CGEventSetIntegerValueField(up, Quartz.kCGMouseEventClickState, 1)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, up)
        time.sleep(0.03)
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
            agent.generate.index_knowledge(agent.rows)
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
