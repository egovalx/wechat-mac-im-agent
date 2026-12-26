"""Conservative send policy shared between desktop and isolated test surfaces."""

import logging
import os
import re
import tempfile
import time
import unicodedata

from wechat_reader.utils.chat_utils import _is_group_chat_name

from src.action.message_sender import TARGET_MISMATCH, WeChatMessageSender
from src.action.system_automation import MacOSSystemAutomation

from .whitelist import contact_key

_logger = logging.getLogger("src.message_sender")

# 微信 4.x 的输入框是自绘控件（radium/xeditor）：AX 读不到内容，编辑菜单里也没有「全选」，
# 全选+拷贝的剪贴板回读在它上面拿不到文字。所以真机上的回读改成：截当前微信窗口，裁出
# 输入框文字区，做 Vision OCR。下面是裁剪参数（单位 pt）：
# - 输入框贴着窗口底部，底边距窗口底约 13pt，下方工具栏（表情/文件/截图/语音/发送按钮）高约 43pt；
# - 输入框顶边是横跨聊天区的一条 1pt 灰色边框线，按行覆盖率检测；检测不到时按固定高度退回。
_COMPOSER_TOOLBAR_PT = 50
_COMPOSER_FALLBACK_TOP_PT = 140
_COMPOSER_BORDER_COVERAGE = 0.85
_COMPOSER_BORDER_GRAY = (205, 242)  # 浅色主题下边框灰度（输入框内背景约 250）
# 微信绿色气泡（RGB 176,240,167，灰度≈212）也落在边框灰度带里；一条长气泡某一行能盖住 70%+ 宽度，
# 只看灰度会把气泡行误当成输入框顶边（裁剪带上整段聊天记录，OCR 回读 = 上一条气泡 + 新输入 → 停止发送）。
# 边框线是中性灰（R≈G≈B），气泡带明显色相，用色差把气泡排除掉。
_COMPOSER_BORDER_MAX_CHROMA = 24

# 空输入框（点过/聚焦后）会显示浅灰占位提示「长按鼠标 语音输入」，OCR 会把它读出来，
# 不能当成已输入的草稿；按文字和下笔灰度两道过滤（浅色主题真实字灰度 < 120，深色主题真实字灰度 > 165）。
_COMPOSER_PLACEHOLDER_KEYS = frozenset({"长按鼠标语音输入"})
_COMPOSER_INK_GRAY = 120
_COMPOSER_DARK_INK_GRAY = 165
_COMPOSER_INK_MIN_RATIO = 0.005

# 只有模拟器（TabControls）还会走这条剪贴板回读：在编辑菜单里点 复制/拷贝，再读剪贴板
_VERIFY_MENU_SCRIPT = '''
    tell application "System Events"
        tell process "WeChat"
            if not frontmost then error "WeChat is not frontmost"
            set didSelect to false
            set didCopy to false
            set editMenu to missing value
            try
                repeat with mbi in (every menu bar item of menu bar 1)
                    try
                        set mbName to name of mbi
                        if mbName is in {"编辑", "編輯", "Edit"} then
                            set editMenu to menu 1 of mbi
                            exit repeat
                        end if
                    end try
                end repeat
            end try
            if editMenu is not missing value then
                repeat with mi in (every menu item of editMenu)
                    set nm to ""
                    try
                        set v to name of mi
                        if v is not missing value then set nm to v as text
                    end try
                    set ch to ""
                    try
                        set v to value of attribute "AXMenuItemCmdChar" of mi
                        if v is not missing value then set ch to v as text
                    end try
                    set mods to -1
                    try
                        set v to value of attribute "AXMenuItemCmdModifiers" of mi
                        if v is missing value then
                            set mods to 0
                        else
                            set mods to v
                        end if
                    end try
                    if (nm is in {"全选", "全部选择", "选择全部", "全選", "全部選擇", "Select All"}) or ((ch is "A" or ch is "a") and mods is 0) then
                        try
                            click mi
                            set didSelect to true
                        end try
                        exit repeat
                    end if
                end repeat
            end if
            if not didSelect then
                keystroke "a" using command down
            end if
            delay 0.15
            if editMenu is not missing value then
                repeat with mi in (every menu item of editMenu)
                    set nm to ""
                    try
                        set v to name of mi
                        if v is not missing value then set nm to v as text
                    end try
                    set ch to ""
                    try
                        set v to value of attribute "AXMenuItemCmdChar" of mi
                        if v is not missing value then set ch to v as text
                    end try
                    set mods to -1
                    try
                        set v to value of attribute "AXMenuItemCmdModifiers" of mi
                        if v is missing value then
                            set mods to 0
                        else
                            set mods to v
                        end if
                    end try
                    if (nm is in {"复制", "拷贝", "複製", "拷貝", "Copy"}) or ((ch is "C" or ch is "c") and mods is 0) then
                        try
                            click mi
                            set didCopy to true
                        end try
                        exit repeat
                    end if
                end repeat
            end if
            if not didCopy then
                keystroke "c" using command down
            end if
            delay 0.2
        end tell
    end tell
'''


def _composer_match_key(text: str) -> str:
    """OCR 比对用的归一化：忽略全半角、大小写、空白和标点/符号（OCR 的标点、emoji 常和原文不一样）。"""
    normalized = unicodedata.normalize("NFKC", text or "").lower()
    return "".join(
        ch for ch in normalized
        if not ch.isspace() and unicodedata.category(ch)[0] not in {"P", "S", "Z", "C"}
    )


def _filter_composer_items(items, gray) -> list[str]:
    """过滤输入框 OCR 结果：丢掉空输入框的浅灰占位提示（如「长按鼠标 语音输入」）等非输入内容（兼容浅/深色主题）。"""
    import numpy as np

    is_dark = bool(gray is not None and getattr(gray, "size", 0) and float(np.median(gray)) < 128.0)
    lines = []
    for item in items:
        text = (getattr(item, "text", "") or "").strip()
        if not text:
            continue
        if _composer_match_key(text) in _COMPOSER_PLACEHOLDER_KEYS:
            continue
        bbox = getattr(item, "bbox", None)
        if bbox is not None and gray is not None:
            region = gray[bbox.y:bbox.y + bbox.height, bbox.x:bbox.x + bbox.width]
            if region.size:
                ink_ratio = (region > _COMPOSER_DARK_INK_GRAY).mean() if is_dark else (region < _COMPOSER_INK_GRAY).mean()
                if ink_ratio < _COMPOSER_INK_MIN_RATIO:
                    continue  # 缺乏高对比笔画：占位提示一类的低对比文字，不是真正输入的内容
        lines.append(text)
    return lines


def _composer_crop(image, divider_x: int | None, scale: float):
    """从整窗截图里裁出输入框的文字区域（不含上方消息列表和下方工具栏，兼容浅/深色主题）。"""
    import numpy as np

    width, height = image.size
    left = (divider_x + round(3 * scale)) if divider_x else round(width * 0.262)
    left = max(0, min(int(left), width - 40))
    right = max(left + 40, width - round(3 * scale))
    bottom = max(1, height - round(_COMPOSER_TOOLBAR_PT * scale))

    top = None
    gray = np.asarray(image.convert("L"), dtype=np.int16)
    rgb = np.asarray(image.convert("RGB"), dtype=np.int16)
    neutral = (rgb.max(axis=2) - rgb.min(axis=2)) <= _COMPOSER_BORDER_MAX_CHROMA
    span_left = min(right - 1, left + round(20 * scale))
    bg_slice = gray[max(0, bottom - round(25 * scale)):bottom, span_left:right]
    bg = float(np.median(bg_slice)) if bg_slice.size else 250.0
    if bg >= 128.0:
        low, high = _COMPOSER_BORDER_GRAY
    else:
        low, high = int(bg + 8), min(120, int(bg + 55))
    for y in range(round(height * 0.35), bottom):
        row = gray[y, span_left:right]
        tint = neutral[y, span_left:right]
        if row.size and ((row >= low) & (row <= high) & tint).mean() >= _COMPOSER_BORDER_COVERAGE:
            top = y + round(2 * scale)
            break
    if top is None or top >= bottom - round(20 * scale):
        top = max(0, height - round(_COMPOSER_FALLBACK_TOP_PT * scale))
    return image.crop((int(left), int(top), int(right), int(bottom)))


class PrivateSender(WeChatMessageSender):
    """The personal assistant requires an exact private title even at paste/Return time."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._last_verified_text = ""

    def _require_target(self, chat_name):
        actual = self._read_chat_title()
        if (
            not chat_name
            or not actual
            or _is_group_chat_name(actual)
            or contact_key(actual) != contact_key(chat_name)
        ):
            raise RuntimeError(TARGET_MISMATCH)

    def _paste(self, delay: float, chat_name: str) -> tuple[int, str]:
        """Prefer WeChat's native Edit->Paste menu item (by localized name or Cmd+V attribute), fallback to key code 9."""
        self._require_target(chat_name)
        script = f'''
            tell application "System Events"
                tell process "WeChat"
                    if not frontmost then error "WeChat is not frontmost"
                    set pasted to false
                    try
                        repeat with mbi in (every menu bar item of menu bar 1)
                            try
                                if (name of mbi) is in {{"编辑", "編輯", "Edit"}} then
                                    repeat with mi in (every menu item of menu 1 of mbi)
                                        set nm to ""
                                        try
                                            set v to name of mi
                                            if v is not missing value then set nm to v as text
                                        end try
                                        set ch to ""
                                        try
                                            set v to value of attribute "AXMenuItemCmdChar" of mi
                                            if v is not missing value then set ch to v as text
                                        end try
                                        set mods to -1
                                        try
                                            set v to value of attribute "AXMenuItemCmdModifiers" of mi
                                            if v is missing value then
                                                set mods to 0
                                            else
                                                set mods to v
                                            end if
                                        end try
                                        if (nm is in {{"粘贴", "貼上", "Paste"}}) or ((ch is "V" or ch is "v") and mods is 0) then
                                            try
                                                click mi
                                                set pasted to true
                                            end try
                                            exit repeat
                                        end if
                                    end repeat
                                    exit repeat
                                end if
                            end try
                        end repeat
                    end try
                    if not pasted then
                        key code 9 using command down
                    end if
                    delay {delay}
                end tell
            end tell
        '''
        rc, _, stderr = self.automation.run_applescript(script, timeout=5)
        return rc, stderr[:200]

    @staticmethod
    def _divider_x(image_path: str) -> int | None:
        """聊天列表和聊天区的分隔线 x 像素（复用读者的布局检测，失败时返回 None 走比例兜底）。"""
        try:
            from src.agent.desktop import detect_divider_x

            _, _, divider = detect_divider_x(image_path)
            return divider
        except Exception:
            return None

    def _read_composer_by_ocr(self) -> tuple[bool, str]:
        """截微信窗口并对输入框文字区做 Vision OCR，返回 (OCR 是否成功执行, 读到的文字)。"""
        try:
            ok, rect, err = self.automation.get_window_rect("WeChat")
            if not ok or rect is None or rect.width < 400 or rect.height < 300:
                _logger.error("[Sender] OCR 校验：获取微信窗口坐标失败: %s", err or rect)
                return False, ""
            with tempfile.TemporaryDirectory(prefix="wechat_composer_ocr_") as tmp:
                shot = os.path.join(tmp, "window.png")
                captured, capture_err = self.automation.capture_screen(rect, shot)
                if not captured or not os.path.exists(shot):
                    _logger.error("[Sender] OCR 校验：微信窗口截图失败: %s", capture_err)
                    return False, ""
                from PIL import Image

                with Image.open(shot) as raw:
                    image = raw.convert("RGB")
                scale = image.width / rect.width if rect.width else 2.0
                crop = _composer_crop(image, self._divider_x(shot), scale)
                crop_path = os.path.join(tmp, "composer.png")
                crop.save(crop_path)
                import numpy as np
                from wechat_reader.ocr.vision_ocr import VisionOCREngine

                gray = np.asarray(crop.convert("L"), dtype=np.int16)
                items = VisionOCREngine().recognize(crop_path)
            lines = _filter_composer_items(items, gray)
            return True, "\n".join(lines).strip()
        except Exception as exc:
            _logger.error("[Sender] OCR 校验异常: %s", exc)
            return False, ""

    def _verify(self) -> tuple[str, int, int]:
        """读取输入框里的文字。

        - 真机（微信 4.x）：输入框是自绘控件，AX 读不到、编辑菜单也没有「全选」，
          剪贴板回读拿不到内容；改为截输入框区域做 OCR。
        - 模拟器（TabControls）：沿用剪贴板回读。
        """
        if isinstance(self.automation, MacOSSystemAutomation):
            ok, text = self._read_composer_by_ocr()
            self._last_verified_text = text
            return text, (0 if ok else 1), 0

        verify_rc, _, _ = self.automation.run_applescript(_VERIFY_MENU_SCRIPT, timeout=5)
        ok, pasted_text = self.automation.get_clipboard_text()
        pbpaste_rc = 0 if ok else 1
        if not ok:
            pasted_text = ""
        self._last_verified_text = pasted_text
        return pasted_text, verify_rc, pbpaste_rc

    @staticmethod
    def _clipboard_text_matches(expected: str, actual: str) -> bool:
        """比对预期文本和回读文本。OCR 与原文标点/emoji 可能有出入，长消息还可能因滚动只读到可见的一段。"""
        exp = _composer_match_key(expected)
        act = _composer_match_key(actual)
        if not exp:
            return not act
        if act == exp:
            return True
        # 输入框可视行数有限：只读到预期文本里连续的一段（开头/中间/结尾）时也算匹配
        if len(act) >= min(len(exp), 24) and act in exp:
            return True
        exp_digits = re.findall(r"\d+", exp)
        act_digits = re.findall(r"\d+", act)
        # Vision OCR 常把 emoji（如 😊）识别成 1~3 个小写字母（如 c / o），短句同样放行，但绝不放行额外中文草稿或错数字
        emoji_count = sum(1 for ch in (expected or "") if unicodedata.category(ch) == "So")
        if emoji_count and exp_digits == act_digits:
            if act.startswith(exp) and re.fullmatch(r"[a-z]{1,3}", act[len(exp):]):
                return True
            if (
                0 < len(act) - len(exp) <= emoji_count * 2
                and re.findall(r"[\u4e00-\u9fff]", act) == re.findall(r"[\u4e00-\u9fff]", exp)
            ):
                return True
        # OCR 偶发个别字识别偏差：较长文本在所有数字完全一致的前提下按相似度放行
        if len(act) >= 16 and exp_digits == act_digits and abs(len(act) - len(exp)) <= max(2, len(exp) // 10):
            import difflib

            if difflib.SequenceMatcher(None, act, exp).ratio() >= 0.92:
                return True
        return False

    # 粘贴前不再单独截图+OCR 预检输入框是否为空（每次约 0.6s）：若框里原本有草稿，
    # 粘贴后的 _verify() 比对会对不上，_clear_input() 直接抛错停止重试，不会误发或清掉草稿。

    def _send_return(self, chat_name: str) -> tuple[int, str]:
        """On real macOS WeChat 4.x, click the bottom-right Send button directly (works regardless of Enter/Cmd+Enter or IME),
        and fall back to hardware Return (key code 36) only if the composer still holds text (e.g. WeChat 3.x).
        """
        if not isinstance(self.automation, MacOSSystemAutomation):
            return super()._send_return(chat_name)
        self._require_target(chat_name)
        ok, rect, _ = self.automation.get_window_rect("WeChat")
        if ok and rect and rect.width >= 300 and rect.height >= 200:
            send_x = int(rect.x + rect.width - 39)
            send_y = int(rect.y + rect.height - 30)
            if self.automation.click_at(send_x, send_y):
                # 发送后回读：输入框清空才算发出去；给两次机会（含第一次没点中/界面清空较慢的情况）
                for wait in (0.35, 0.5):
                    time.sleep(wait)
                    self._clear_clipboard()
                    remaining, verify_rc, _ = self._verify()
                    if verify_rc != 0:
                        return -1, "已点击发送按钮，但发送后无法确认输入框状态（截图/OCR 失败）"
                    if not remaining:
                        return 0, ""
            # Ensure focus returns to composer (deselecting any highlight) before Return fallback
            self.automation.click_at(int(rect.x + rect.width * 0.62), int(rect.y + rect.height - 82))
            time.sleep(0.1)
        # Fallback for WeChat 3.x (no Send button at bottom-right): deselect + hardware Return (key code 36)
        self._require_target(chat_name)
        script = '''
            tell application "System Events"
                tell process "WeChat"
                    if not frontmost then error "WeChat is not frontmost"
                    key code 124
                    delay 0.05
                    key code 36
                end tell
            end tell
        '''
        rc, _, stderr = self.automation.run_applescript(script, timeout=5)
        return rc, stderr[:200]

    def _clear_input(self, chat_name):
        # Upstream normally deletes an unexpected draft and retries. Leave it for manual inspection.
        if not self._last_verified_text:
            raise RuntimeError("输入框回读为空（OCR 没读到输入框里的文字，可能未粘贴成功或截图/OCR 失败），停止重试")
        preview = self._last_verified_text[:40]
        raise RuntimeError(f"输入内容与生成结果不一致（读到 {len(self._last_verified_text)} 字：{preview!r}），停止重试")