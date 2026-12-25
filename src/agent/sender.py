"""Conservative send policy shared between desktop and isolated test surfaces."""

import time

from wechat_reader.utils.chat_utils import _is_group_chat_name

from src.action.message_sender import TARGET_MISMATCH, WeChatMessageSender
from src.action.system_automation import MacOSSystemAutomation

from .whitelist import contact_key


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
        """Prefer WeChat's native Edit->Paste menu item (immune to Chinese IME/hotkey hooks), fallback to key code 9."""
        self._require_target(chat_name)
        script = f'''
            tell application "System Events"
                tell process "WeChat"
                    if not frontmost then error "WeChat is not frontmost"
                    try
                        click menu item "粘贴" of menu 1 of menu bar item "编辑" of menu bar 1
                    on error
                        try
                            click menu item "Paste" of menu 1 of menu bar item "Edit" of menu bar 1
                        on error
                            key code 9 using command down
                        end try
                    end try
                    delay {delay}
                end tell
            end tell
        '''
        rc, _, stderr = self.automation.run_applescript(script, timeout=5)
        return rc, stderr[:200]

    def _verify(self) -> tuple[str, int, int]:
        """Prefer native Edit->Select All + Copy menu items (immune to Chinese IME/key-code drops), fallback to key codes."""
        script = '''
            tell application "System Events"
                tell process "WeChat"
                    try
                        click menu item "全选" of menu 1 of menu bar item "编辑" of menu bar 1
                        delay 0.15
                        click menu item "拷贝" of menu 1 of menu bar item "编辑" of menu bar 1
                    on error
                        try
                            click menu item "Select All" of menu 1 of menu bar item "Edit" of menu bar 1
                            delay 0.15
                            click menu item "Copy" of menu 1 of menu bar item "Edit" of menu bar 1
                        on error
                            key code 0 using command down
                            delay 0.2
                            key code 8 using command down
                        end try
                    end try
                    delay 0.2
                end tell
            end tell
        '''
        verify_rc, _, _ = self.automation.run_applescript(script, timeout=5)
        ok, pasted_text = self.automation.get_clipboard_text()
        pbpaste_rc = 0 if ok else 1
        if not ok:
            pasted_text = ""
        self._last_verified_text = pasted_text
        return pasted_text, verify_rc, pbpaste_rc

    def _focus_input(self):
        rc, error = super()._focus_input()
        if rc:
            return rc, error
        self._clear_clipboard()
        text, copied, read = self._verify()
        if copied or read or text:
            raise RuntimeError("输入框已有草稿或无法确认内容，停止粘贴")
        return 0, ""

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
                time.sleep(0.35)
                self._clear_clipboard()
                remaining, _, _ = self._verify()
                if not remaining:
                    return 0, ""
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
            raise RuntimeError("输入框未粘贴成功（未获焦点或被输入法拦截），停止重试")
        raise RuntimeError(f"输入内容与生成结果不一致（读到 {len(self._last_verified_text)} 字），停止重试")
